# flux-tray

Flux Tray is a personal tray application for XFCE on Void Linux, written for Python 3.12 or newer and GTK3 and for no other setup. It takes in what several services have to say (news feeds, Twitch and YouTube live channels, weather and its alerts, podcasts and series, package updates), keeps track of it, and shows it in one tray icon and one popup. What is muted, saved for later, highlighted or checked, and when, is decided by rules of your own in `config.conf`; what the app does and does not do yet in that respect is in [docs/DESIGN.md](docs/DESIGN.md).

Working on it with an assistant? Start with [AGENTS.md](AGENTS.md).

## Features

### Tray icon, popup and feeds

- **Tray icon** with these states:
  - nothing unread: the current temperature
  - green disc with their number: unread news
  - red disc with their number: package updates available
  - a weather alert in force: the temperature, or the disc with the number, takes the alert's colour (yellow, orange or red); nothing blinks

  Live Twitch and YouTube channels are deliberately not counted in the badge.
- **Popup list** grouped by feed. Left-click a row to open it and mark it read, right-click a row to mark it read only, click the bookmark icon in front of a row to save it for later (see Read later), click a feed header to mark the whole feed read, right-click it for the feed menu (below). Hovering a news item shows its categories and author (and, for G1line, its summary). An entry that a feed edits after the app has seen it (its `updated` time moves on) comes back as an unread item marked `🔴 LIVE`, listed first, with a second notification sound; an entry is announced as updated at most once an hour, so a feed that stamps every entry with the time it was fetched does not announce them all at every check, and a feed that gives its entries no `updated` time never does. The popup auto-opens on new items and does not hide when it loses focus (click elsewhere, switch windows): it closes when the last unread news item is read (with no package update left; read-later items do not hold it open), on a right-click on an empty part of it, on Escape, on a click on the tray icon, and when you start a stream, a command or a media item from it. While the Media accordion is open it does not close on its own (see "The popup" below). If it is already open when something new arrives, the list is updated in place (scroll position and an open Launch list are kept).
- **Breaking news:** a news item whose title, or one of whose categories, contains the word "breaking" (whole word, any case, accents ignored) pulses a light red in the popup until you read or dismiss it; the categories are the ones listed in the item's tooltip. The words are configurable: put them under `[highlight]`, one per line or separated by `|` (for example `breaking|urgent`); with no `[highlight]` lines the default is `breaking`.
- **Feeds:** per-feed check intervals, custom display names, mute phrases (global, in `[mute]`) and per-feed mute rules (see below). Items older than 24 h are silently marked seen the first time they are seen. A feed that fails to load is retried after 2 minutes rather than a full interval, and feeds are not polled while offline. At most 500 unread items are kept; the oldest beyond that are dropped (they stay marked as seen and never come back). The feed sections appear in the order of the `[feeds]` lines in `config.conf`, whichever feed has the newest item, so reading an item never moves a feed; reorder the lines to reorder the sections.
- **G1line:** the news API of g1line.ro is not RSS, and has its own reader: put `https://g1line.ro/api/news.php|G1line` in `[feeds]` (the name is the header; the address is recognised as it is written, and a feed at any other address goes through feedparser as before). Each read asks for the 30 newest items. A row reads `source: title`; a left click opens the source's own page; hovering shows the title if it is cut, then the summary, then the region as a category (so `category=Europa` in the fourth or fifth field mutes it or sends it to Read later). The API gives a day and no time, so its items carry no date and the 24 h rule above does not apply: the first read shows all 30, later reads only what is new. The summaries are kept in memory, not in `state.json`: after a restart they come back with the first check, and a saved item shows its summary only while the API still lists it.
- **Read later:** the bookmark icon in front of a news item moves it from the unread list to a separate **Read later** list under the feeds. It is not counted in the tray badge, never changes the icon, plays no sound and does not open the popup. Left-click a saved item to open it (it leaves the list), right-click it or use its minus icon to remove it without opening. Left-click the **Read later** header to open every saved item as a browser tab, one after another, newest first; they all leave the list, as opening one does (offline the click does nothing, like the other news headers). Saved items are kept in `state.json` until you open or remove them. A feed's right-click menu can also make a category or an author **send new items straight to Read later** (see Per-feed rules); an item that matches both a mute rule and a read-later rule is muted.

### Live streams

- **Twitch:** live channels are polled (every 15 minutes by default, `interval=` in `[twitch]`; optionally only during per-channel schedules, see below) through Twitch's unofficial GQL API (no app registration), in batches of 20 channels. Rows read `<name> - <category> - <viewers> - <elapsed>`, where `<name>` is the channel's display name from the config (the channel name when it has none) (e.g. `channel - Chess - 283 - 3h 21min`; the stream title is the tooltip), and the bullet turns into a play triangle on the channel that's playing. Click a row to play it with `streamlink` and `mpv` at the configured quality (default `best`); the popup closes, and a second click on another channel reuses the same maximized mpv window. If either binary isn't installed, or launching fails, it opens the channel in your browser instead.
- **YouTube Live:** live channels are polled (every 15 minutes by default, `interval=` in `[youtube]`; same per-channel schedules) via `streamlink --json <channel>/live` per channel -- no API key, and the same extraction path used for actual playback, so the check can't disagree with what clicking the row does. There's no keyless batch API for YouTube, so this is one streamlink call per channel (heavier than Twitch's single batched request). Shares the same "Live now" list, quality config, and browser fallback as Twitch. Viewers and elapsed time come from one extra request to the live page for each channel that is live (best effort: if YouTube doesn't give them, the row simply omits them).
- **Player window titles:** mpv's title is `<Site> · <name> · <stream title>` for both platforms, with the configured display name when the channel has one and otherwise the name the platform gives. Emoji are left out of the stream title (text in every script stays).
- **Cycling live channels:** while a stream is in the mpv window, **Right** and **Left** play the next or previous channel that is live (as of the last check, Twitch before YouTube, wrapping round), unless it is the only one. The keys are an input section that the app holds over its own connection to mpv: when the stream is replaced by a file, or the app ends, mpv's own Left and Right (seeking) are back.

### Podcasts, series and movies

- **Podcasts** (`[podcasts]` in `config.conf`, one per line: `source|display name|options`): an RSS or Atom feed with audio or video enclosures, a YouTube channel or playlist, or `yt-dlp:<url>` for any other site yt-dlp reads. A podcast is read newest first: the first time it is read only its latest episode waits and the older ones count as watched, and an episode that appears later is new and plays the notification sound (nothing else happens). A feed is asked whether it changed (its ETag and Last-Modified are kept in `media.db`, next to `state.json`) and is not read again when the server says it did not; a server that refuses, or a page that is no feed, shows as the error of the row. `keep=<n>` in the options is how many unwatched episodes stay downloaded for that podcast (without it `ahead=` of `[media]` decides; `0` downloads only when you click). The files go to `path=` of `[media]` as `<Podcast>/<Podcast> - <date> - <Title>.mp3`, and a finished file that is already there under that name is used, not downloaded again. A podcast is never looked up on TMDb or OMDb. Click its row to play the newest unwatched episode (from where you stopped), with the downloaded ones behind it as a playlist, or to download it first. **Podcasts that were in `[media]`** (a feed, or any source with order `newest`) are not read there any more: the Podcasts accordion names them in a notice (the log does once) and you move the lines to `[podcasts]` by hand. What was watched is not carried over: each podcast starts again at its latest episode.
- **Sources** (`[media]` in `config.conf`, one per line: `source|display name|order`): an [archive.org](https://archive.org) collection (each item an episode) or item (each video or audio file an episode, so a movie is one); a **YouTube** channel, playlist or video, read by yt-dlp (a channel's *Podcasts* tab is a list of shows: each show is opened and its episodes used; its *Videos* tab or one show's playlist work as well); any podcast or video RSS/Atom feed with audio or video enclosures; `yt-dlp:<url>` for any other site yt-dlp supports (Vimeo, Twitch videos, PeerTube, ...); or a plugin of your own, for any site at all (see Media plugins below). Everything is DRM-free: sites that need a login or that protect their streams (the usual streaming services) do not work, unless yt-dlp itself can read them with the cookies you give it in `ytdlp=`.
- **Checking:** every hour by default (`interval=<minutes>`, minimum 10), and again as soon as the network is back. A source that cannot be read keeps what is known of it until the next check. The first check only sets the baseline: nothing is announced for what already exists. `config.conf` is watched for changes: a source added to it, by hand or by something like a browser extension appending a line, is read within a second or two (only the new sources are checked, and a check already running is not interrupted), and a name, an order or `ahead` that you edit shows on the rows at once.
- **Order:** an archive.org source is read as a series, from its first episode (`oldest`); a feed or a YouTube channel starts at its latest episode (`newest`) and is a podcast, which belongs in `[podcasts]` (a plugin says which it is with its `ORDER`; a feed or a YouTube playlist that is a series wants `|oldest` in `[media]`). Episodes are ordered by `S01E05` / `1x05` in their titles where there are some, otherwise by date. A `[media]` source that starts at its latest episode (`newest`, and not marked `movie`) is not read any more (see Podcasts above); every other source is listed under **Media**.
- **Downloads:** the next `ahead=<n>` unwatched episodes of every source (2 by default; `0` downloads only when you click) are kept on disk, one download at a time, into `path=<folder>` (default `~/videos`) as `<Source>/<Source> - S01E05 - <Title>.mp4` (the date instead of the number when the title has none, and the series name and number are cut from the title since they are already there). Downloads resume where they stopped after an interruption or a restart, and a failed one is retried at the next check or by clicking its row. For archive.org the h.264 version is preferred over the original and the small derivatives. Nothing is deleted when an episode is watched. An HLS download to `.ts` or `.mkv` can be **watched while it downloads**: once about a minute of video has arrived its row says `Click to watch while it downloads` and a click plays the unfinished file, which mpv keeps playing when it is renamed at the end. How far you got is measured against the playlist's length, since mpv's own length of a growing file is only an estimate, so watching it through counts as watched (`.mp4` cannot be watched early, its index is written last; nothing else is tracked when the length is not known). **How large a video is downloaded** follows the screen: of the versions a stream offers, the best one that fits the monitor (measured as a player shows it, scaled to fit, with 15 % to spare, so 1440x720 fits 1366x768 and 1920x1080 does not) is taken; when the only version is larger than the screen it is taken anyway, and when several are larger the smallest. This holds for HLS streams and, through yt-dlp's `-S res:`, for YouTube and the other sites yt-dlp reads. The monitor's own size is used (and re-read when monitors change); `screen=<width>x<height>` in `[media]` says another one, for a TV for instance, and `ytdlp=-S res:480` overrides it for yt-dlp.
- **Subtitles:** every subtitle file (`.srt`, `.vtt`, `.ass`) an archive.org item has, and the English subtitles of a YouTube video (not the automatic captions; `ytdlp=--sub-langs en,ro` for others), are saved next to the video with their language, `<name>.en.srt`, and mpv loads them on its own. From fsonline.one it is one subtitle: the Romanian one if the site has it, otherwise the English one (never both). RSS feeds carry none; a plugin can give any.
- **The popup:** the sources are in two slide-up accordions at the bottom, both closed until their header is clicked. **Podcasts** lists the podcasts of `[podcasts]` that have an episode to watch and is not there at all while none has, except that it is shown, with a notice at its top, while podcast lines are left in `[media]`; its header counts the podcasts. **Media** lists the series and films in its *Watch* tab (the *Discover*, *Track* and *Seen* tabs are described below; the four tabs share one line, without scroll arrows). A row reads `Source - S01E05 Title - ready - 2 new`. The marker is green when the next episode is on disk, amber while it is queued or downloading (with the percent), red when the download failed (the reason is in the tooltip, which also shows the unwatched count and the last episode watched; the title's details are in the hover preview with the poster, not in the tooltip) and grey when it is not downloaded. Click the row to play the next unwatched episode in the shared mpv window, or to download it first if it is not on disk. A new podcast episode only plays the notification sound; a new episode of a series or a film makes no sound and does not open the popup (its row is updated, and it is there when you open the popup). Neither accordion counts in the tray badge, and what is in them does not keep the popup open: when the last news item is read, dismissed or marked read, the popup closes even with podcasts, series, films or Discover and Track titles waiting (a popup you open by hand shows them). The one exception is the Media accordion while it is open: the popup then stays, with "No unread items" in the list, until you right-click an empty part of it, press Escape or click the tray icon (an open Podcasts accordion does not hold it). A podcast that cannot be read is listed under Podcasts only while another podcast has something new; a `[media]` source that no source plugin understands stays under Media, where its error is shown. Downloads update the rows in place.
- **Watched:** an episode counts as watched when playback reached 90 % of it, or got to its last 20 seconds after at least half, and at least half of it was actually played (seeking over it to find your place does not count; carrying on from where you stopped counts what came before); the next one is then downloaded. mpv not answering for a few seconds (a laptop waking from sleep) does not end the tracking. A series is played as a playlist of the downloaded unwatched episodes; when mpv goes on to the next one by itself, that episode is tracked in the same way (shown as playing, marked watched or remembered where it stopped), and an episode that finishes downloading meanwhile is added to the playlist. The state (episode lists, what is watched and downloaded, where each unfinished episode stopped) is in `media.json` next to `state.json`.
- **Removing:** right-click a source's row for a small menu. *Remove from list* takes the source's line out of `[media]` (of `[podcasts]` for a podcast) and forgets what was known of it; it is offered when every episode of the source is watched (otherwise the button is greyed and the tooltip says how many are left). When two or more sources are fully watched, *Remove all N fully watched* takes them all out at once, and its tooltip lists them. Downloaded files stay on disk, as they do when an episode is watched. A podcast that is caught up also reads "all watched", and removing it unsubscribes it, which is why this is a button in a menu and not a bare right-click like on a news item.
- **Carrying on:** an episode that is not finished starts again from a few seconds before where it stopped, also when a stream (or another file) took over the mpv window in between: files and streams share one window, the way one stream replaces another, and a stream that was in it is stopped.
- **Taking an episode back:** *Mark as not watched* in the right-click menu puts the last watched episode back (for a movie waiting to be removed it reads *I didn't finish it* and also stops the removal). Use it when an episode was played to its end while you were asleep.
- **Keeping some watched files** (`behind=<n>` in `[media]`, unset by default): only the `n` most recently watched episodes of a source keep their files; when another is watched, the files of older watched ones (video and subtitles) go to the desktop Trash, and the episodes stay marked watched, so they are not downloaded again. `behind=0` keeps none. Nothing is ever deleted without the setting, and nothing outside the media folder is touched.
- **Movies:** put `movie` in the third column of a source's line (`https://archive.org/details/some-film|Some Film|movie`). Once it is watched through, the movie waits `grace=<hours>` (default 24; `0` removes it at once) and is then removed: its file to the Trash, its line out of `[media]`, what is known of it forgotten. Until then its row says when, and right-click offers *I didn't finish it*. The right-click button of a watched movie reads *Remove movie and its file* and does it at once. Removal is checked when the app starts and at every media check.
- **Sleep timer** (`sleep=<minutes>` in `[media]`, off by default, minimum 5): after that long without any key or mouse input while an episode or movie plays, mpv is paused with the question *Still watching? Press any key to carry on*, and carries on at the next input, so a film that nobody watches does not run to its end and get counted. It needs the X11 screensaver library (`libXScrnSaver`, `sudo xbps-install libXScrnSaver`) and does nothing without it. Choose a time shorter than a stretch you would watch without touching anything, or it will interrupt you.
- **Discovery:** a list of titles under the sources in the Media section. Configure it with `discovery=` in `[media]` to name the sources that list titles, such as IMDb's charts (`discovery=https://www.imdb.com/chart/moviemeter/ movie, https://www.imdb.com/chart/tvmeter/ series`). A row shows the title with, before it, a green **▲** and the number of places it went up its chart or a red **▼** and the places it went down (it stays until the title moves again; none for a title that has not moved, or that has been seen only once), then on the second line `movie` or `series`, its rating and genres (no site or chart name); titles come in the order of their chart, and one that leaves the chart leaves the list (and comes back with it). A title has no age limit: it stays until you dismiss it, however long the app was off or the chart could not be read. New titles make no sound and do not open the popup; they are in the list when you open it. **Left-click** a title to have it downloaded: it goes on the *watch list* (below) and leaves this tab. **Right-click** to dismiss it: it is never shown in Discover again, but it is in the **Seen** tab (the last one), and a left click there brings it back: it goes on the watch list and is in Track, as if it had been chosen in Discover. That tab lists, in alphabetical order, what was dismissed (by a right click in Discover or by *Stop tracking*) and is on none of your lists, also a title that has left its chart and one whose film you watched and removed; it is not counted in the header. IMDb's charts are read from the page itself, which gives each title's rating and poster: they are in the row and in the hover preview at once, and the rating of the chart is the one shown (a poster that is already cached is used before it). IMDb's firewall answers a plain request with an empty page, so the page is fetched through the r.jina.ai proxy, asked for the page's HTML; if that fails too, the proxy's text gives the titles only, with no rating or poster of their own. With an `omdb_key` and/or a `tmdb_key` in `[media]` the titles are then looked up, by IMDb id where there is one: genres, poster, rating and plot, shown in the row and in the preview you get by hovering it. A lookup that fails (no network, a rate limit, a wrong key) is simply tried again later; only a title the service does not know is remembered, for a week. OMDb is asked at most `omdb_daily_limit=` times a day (1000, a free key's), the count kept across restarts, and a `tmdb_key` is used as soon as it is in the file (the `tmdb=on` line of earlier versions is not read any more, and a `tmdb=off` no longer switches the key off: take the key out to stop using TMDb). **TMDb's own charts** can be named too: `discovery=https://www.imdb.com/chart/moviemeter/ movie, tmdb-charts:trending-movie movie, tmdb-charts:trending-tv series` adds what is trending on TMDb this week (`popular-movie` and `popular-tv` are TMDb's popularity lists; 20 titles each). Each title comes with its poster and the IMDb id TMDb has for it, so a film that is on IMDb's chart too is one row, with the place and rating of the chart that is named first; TMDb gives no rating of its own to the row, OMDb's IMDb rating is looked up as for any title. A chart needs the `tmdb_key`, the *API Read Access Token* of your TMDb account (the short *API Key* is not used). Caches (`metadata_cache.json`, `media_cache.json`, `omdb_quota.json`, `posters/`) sit beside `config.conf` and are safe to delete.
- **The watch list:** a title that is left-clicked (a chart title is not a page that can be downloaded) is looked for on the sites: every plugin that has a `find` function (see Media plugins) is asked whether it has the title, at once and then at every media check, for as long as none has. Meanwhile it is in the Track tab as *Looking for a source…* (that tab lists the title added last first, whether it is still looked for or followed). When a site has it, it becomes a source like any of `[media]`, read at every check from then on (a series is followed as new episodes appear) and downloaded by the same rules: `ahead`, `behind`, `grace`, `path`. A film is removed after you have watched it, as films marked `movie` are. Sources added this way go before the ones in `config.conf` in the Watch tab, those that can be watched now first, then the newest. A film that a site has leaves the Track tab for the Watch tab (a title that already is a page of a site, with no search needed, does so at once); a series that was found stays in the Track tab as *Monitoring for new episodes…* until it is removed from the Watch tab (its right-click menu) or you stop tracking it; A title that a site was found to have, whose plugin is not loaded any more (its file was removed or parked), is looked for again by the plugins that are: at the next full media check its source is dropped, its downloads stopped, and it is in the Track tab as *Looking for a source…* until one has it. This is only done to a source with nothing of yours in it; one with an episode on disk or watched stays in the Watch tab to be watched (its row says that no plugin reads it), and nothing is done while a plugin failed to load, since it may be that one. *Stop tracking* (or a right-click on the row) takes a title off the list for good and, for a series that was being followed, stops reading and downloading it, leaving what was downloaded to be watched. A series on the list has a **Start from…** button in the Track tab, to begin it at a season and an episode instead of the first: the episodes before it count as watched, so they are not downloaded, announced or counted as waiting, and the start is that episode itself. It can be set at any time, also while a site is still being looked for, and moved or taken away (*From the beginning*), which gives back only the episodes it had skipped; it needs episodes that carry a season and an episode number, and an episode that does not is never skipped.
- **The library** (`engine=new` in `[media]`; being built, off by default, and the old Discover, Track and Seen stay as they are without it): Discover, Track and Seen come from TMDb and are kept in `media.db`. It needs `tmdb_key=` (the API Read Access Token of themoviedb.org); `omdb_key=` adds the IMDb rating. **Discover** lists what `[catalogs]` names, each line `source|display name (optional)|order (optional)`: `trending` (TMDb's trending titles of the day, about 60, the default when there is no line) or `list:<id>` (a public TMDb list, or one of your own that is private; its order is its own, or TMDb's `vote_average.desc`, `release_date.asc`... if the third column says so), and a title that is not out yet is listed with the day it comes out. A trending title shows a green ▲n or a red ▼n for the places it last moved. A left click puts a title on **Track**, a right click on **Seen** (a click on a Seen row tracks it again, **Stop tracking** sends a tracked title to Seen). `queue=<id of your TMDb list>` makes the list you edit on themoviedb.org your Track and Seen: a title on it is tracked, its comment may say `seen` (the title is seen, and stays so if the app's data is wiped) or `from S02E05` (where a show is to be started); a title taken off the list stops being tracked. The list is read with every check (`interval=`) and the catalogs every six hours. Only a change on the list since it was last read counts, so what you did in the tray holds while the list stays as it was. Hovering a title shows the same preview as before (ratings, genre, runtime, cast, plot...), asked of TMDb and OMDb when you first hover it and again after a week, with TMDb's attribution at the bottom, and a *Rated* row (R, TV-MA) where the old preview had none. The rows of the three tabs are made when the accordion is opened, so a popup that is built with it closed costs a few milliseconds. **Not yet:** nothing is looked for or downloaded for a tracked title (Watch is still the old one), and a tracked title shows no *Start from…* button.

### Music

- **Playlists** (`[music]` in `config.conf`, one per line: `source|display name|options`): a YouTube or YouTube Music playlist, a SoundCloud set, a Bandcamp or Mixcloud page (anything yt-dlp reads), a radio (an `.m3u` or `.pls` address, or `stream:<url>` for a plain Icecast address), or a folder or `.m3u` or `.pls` file on this computer (`~/Music/albums`). The options are the words `shuffle` and `loop`. Spotify, Apple Music and Tidal cannot be played (DRM). A playlist's songs are read at the start (a line added later is read the next time the popup is built) and again when you open it and the last reading is more than a day old.
- **The popup:** a **Music** accordion above Podcasts, closed until its header is clicked, there while `[music]` has a line or a song is saved (its header counts nothing and it never keeps the popup open). A playlist's row reads `Name - 12 songs`; clicking it opens its songs, **▶** plays it, and **■** (the same button while it plays) stops it. Clicking a song plays the playlist from that song, and clicking the song that plays pauses it and goes on. A radio has no songs to show: clicking it plays it. The row that plays and the song that plays have a blue marker. The popup closes when music starts. A playlist that cannot be read says so on its row (the reason is in the tooltip), and a click reads it again.
- **Playing:** music plays in a second mpv of its own (no window), never the shared video window. A film or a live stream that starts there pauses the music, which does not go on by itself; the music mpv ends after being idle for five minutes.
- **Saving:** the **♥** on a song downloads its best audio as the site has it (no re-encoding, its tags written when `ffmpeg` is installed) into `path=` of `[music]` (default `~/Music/`) as `<Playlist>/<Artist> - <Title>.<ext>`, one at a time, and puts it in **Saved**, the first row of the accordion, which is also written as `Saved.m3u` in that folder so any player can open it. The heart shows `♥…` while a song waits, the percent while it downloads and `♥!` when it failed (click it to try again). A song is saved once, whichever playlist it is in, and a saved song plays from its file. Clicking the heart of a saved song takes it off the list and sends its file to the Trash. A song that did not finish downloading is downloaded again at the next start. A folder, a file and a radio have no heart.
- **Offline:** with no connection the playlists that need one are greyed and their songs hidden; **Saved** and the folders and files on this computer still play, and Saved plays shuffled.

### Media plugins

A plugin is a Python file that teaches the Media section a site. The built-in ones are in `addons/media-plugins/` of the checkout (so `git pull` updates them, and nothing is copied); a plugin of your own goes there too. Nothing in `~/.config/flux-tray/media-plugins/` is read any more. Plugins are loaded at the next check after you save them, with no restart. A file whose name starts with `_` or `.` is not loaded, which is how a plugin is parked (and brought back by renaming it). A plugin that does not load is named on the row of any source that needed it. A plugin runs inside the app with your permissions, like the scripts in `[launcher]`, so only keep files there that you wrote or read.

Built-in plugins (in `addons/media-plugins/`):
- `fsonline_one.py` — fsonline.one series and movies (with `find` for the watch list)
- `_sitefilme_com.py` — sitefilme.com movies (with `find` for the watch list), **parked**: the underscore at the start of its name keeps it from being loaded, so fsonline.one is the only site asked for a title, a film or a series. Rename it to `sitefilme_com.py` to use it again
- `imdb_charts.py` — IMDb chart discovery (movies/series charts)
- `tmdb_charts.py` — TMDb chart discovery (trending or popular movies and series; needs the `tmdb_key`)

A `[media]` line reaches a plugin in one of two ways: the plugin's `matches(line)` returns true for it (plugins are asked before the built-in drivers, so one can also take over a site they handle), or the line starts with the plugin's name and a colon, `retrotv:the-show|Retro TV`, and the plugin gets what follows the colon.

```python
# addons/media-plugins/retrotv.py
from flux_tray.media import fetch_json      # get JSON with a timeout; see "Helpers" below

NAME = 'retrotv'     # optional: the name for `retrotv:...` lines (default: the file name)
ORDER = 'oldest'     # optional: 'oldest' for a series, 'newest' for a podcast (default)

def matches(source):                 # optional: which [media] lines this plugin takes
    return source.startswith('https://retrotv.example/show/')

def list_episodes(source):           # required: (title, episodes), oldest first
    show = fetch_json(source.replace('/show/', '/api/show/'))
    return show['name'], [
        {'id': e['slug'], 'title': e['title'], 'date': e['aired'],
         'url': e['video'],                                    # the file to download
         'subs': [{'url': s['file'], 'lang': s['lang']} for s in e.get('subtitles', [])]}
        for e in show['episodes']]
```

That is a complete plugin: the app downloads each `url` (resuming, with the subtitles) and does everything else. An **episode** is a dict with

- `id`: any string or number, unique within the source and stable between checks (it is what "watched" is remembered by);
- `title`, and `date` as `YYYY-MM-DD` (anything else is ignored). Titles with `S01E05` or `1x05` are ordered by it, otherwise episodes are ordered by date, and episodes the site cannot tell apart stay in the order you listed them, so list them **oldest first**;
- `url` (and `ext`, `.mp4` by default or taken from the url) for a file to download, and `subs`, a list of `{'url': ..., 'lang': 'en', 'ext': '.srt'}` (`lang` and `ext` optional). Either may carry `headers`, a dict such as `{'Referer': 'https://...'}`, for a site that wants them;
- `season` and `episode` as whole numbers when you know them: they give the `S01E05` in the row and in the file name, and the order. Without them the numbers are read from `S01E05` or `1x05` in the title, so with them the title can be just the episode's own name;
- anything else you like (a `ref`, a page address), which is kept and handed back to you. The `url` is a file, not the page it was found on: keep the page in `ref`.

Two more functions are optional. Give episodes no `url` and define **`resolve(episode)`** to look the file up only when it is about to be downloaded (the way archive.org collections work, so that a check does not make a request per episode); it returns `{'video': {'url': ..., 'ext': '.mp4', 'headers': {...}}, 'subs': [...]}` (`headers` optional). A video whose url is an **HLS playlist** (`.m3u8`, a master or a media playlist) needs nothing more: it is downloaded with ffmpeg, which copies the version that suits the screen (see Downloads above) without re-encoding into an `.mkv` (or `.ts` or `.mp4` if `ext` says so). Progress is real, since the length is read from the playlist; a live stream is refused; the file appears under its final name only when complete; and a subtitle that fails to download is skipped instead of failing the episode. Or define **`download(episode, base, progress, cancelled)`** to fetch the files yourself (a command-line downloader, a site that needs a session): save the video as `base` plus its extension and each subtitle as `base.<lang>.<ext>`, call `progress(done_bytes, total_bytes_or_None)` now and then, stop when `cancelled()` is true, and return `{'video': path, 'subs': [paths]}`. This is how the yt-dlp driver, which is built the same way, works.

A plugin that knows what is new on its site can also define **`fetch_discovery(types, existing_media_urls=None)`**, returning a list of dicts `{'id': url, 'title': 'Name (2024)', 'type': 'movie' or 'series', 'url': url, 'date': 'YYYY-MM-DD', 'year': '2024', 'image': ..., 'genre': [...], 'quality': 'hd' or None}` (everything but `title` and `url` optional). `types` is the tuple from `discovery_types=` (`('movies', 'series')`), and `existing_media_urls` the pages already in the Media list. The year is read from `year` or from a `(2024)` ending the title; do not put the date the item was found in `year`. Give `tmdb_id` and `imdb_id` where the site knows them (on an item, and on an episode from `list_episodes`): without them the app looks the title up. Return the items that are new *recently*, not since the app last ran: the app has no way to ask for the ones that came while it was off.

A plugin that can say where a title is on its site defines **`find(title, year, imdb_id, kind)`** (`year` and `imdb_id` may be `None`, `kind` is `'movie'` or `'series'`) and returns the address of the title's page on its site, which the same plugin reads with `list_episodes`, or `None`. It is called from a thread and may take a while; it should not raise (the app catches what does and tries the next plugin). The app saves the address as the source `<plugin name>:<address>`. The plugin can also declare **`FIND_PRIORITY`** (a number; plugins are asked lowest first, 100 if it declares none) and **`FIND_KINDS`** (`('movie',)`, `('series',)` or both, the default) so that it is only asked for what it has. The app names no site.

A **chart** is a plugin that lists titles with `list_episodes` and is named in `discovery=` by the address it matches (`discovery=https://www.imdb.com/chart/moviemeter/ movie`), or by `<plugin name>:<what follows>`. Each episode becomes a title of the discovery list: `id` an IMDb id (`tt...`) where it is one (it then identifies the title everywhere), `title`, `url`, and optionally `year`, `rating` (the IMDb rating, a number above 0 and up to 10) and `image` (a poster, an `https://` address): they are shown at once, before any lookup, and a rating given is the one shown. Note that the app takes the plugin's name off a `<name>:<source>` line before it calls `list_episodes`, so a plugin that is named that way receives `moviemeter` and not `imdb-charts:moviemeter`.

**Helpers** you can import from `flux_tray.media`: `fetch_json(url)` (a GET with a User-Agent and a timeout, returns the parsed JSON), `download_file(url, dest, progress=None, cancelled=None)` (resumable) and `season_episode(title)`. Do your own requests with a timeout: a plugin that hangs stops the checks of every source until it returns. Whatever a plugin raises is shown on its source's row, so `raise ValueError('the site changed its layout')` is a fine way to say what went wrong.

To try a plugin without waiting for a check, run this in a terminal with the line you would put in `[media]`:

```
cd ~/projects/flux-tray && python3 -c "
import sys
from flux_tray.constants import MEDIA_PLUGIN_DIR
from flux_tray.mediasources import MediaSources
sources = MediaSources(MEDIA_PLUGIN_DIR); sources.refresh(); print('not loaded:', sources.errors or 'none')
driver, given = sources.driver_for(sys.argv[1]); title, episodes = driver.list_episodes(given)
print(driver.name, '-', title, '-', len(episodes), 'episodes'); [print(e) for e in episodes[:3]]" 'retrotv:the-show'
```

### Weather

- **Weather** (Open-Meteo): today's temperature (right now, with one decimal), high/low, wind and rain, with a 5-day forecast behind the `›` button (it turns into `‹` in the same spot, so a second click on it goes back). The popup is as wide as the wider of the two views needs, anchored to the right edge of the screen: two-digit or negative forecast temperatures make it grow to the left, and it does not change size when you switch views. Refreshed every 30 minutes by default (`interval=<minutes>` in `[weather]`, minimum 5).
- **Severe-weather alerts** (optional, `alerts=true` in `[weather]`): polls the MeteoAlarm feed for your country on the same cycle as the weather, filtered to the region matching the configured coordinates (country and region are reverse-geocoded via OpenStreetMap once and then stored in `config.conf`; delete the `country=`/`region=` lines to resolve them again; Europe only, since MeteoAlarm only covers European countries; if your coordinates resolve to a country it doesn't cover, the app writes `alerts=false` into `config.conf` itself). An active alert is color-coded by severity (yellow/orange/red for moderate/severe/extreme) and colours the matching weather value on the first slide and the tray icon. On the tray icon, with nothing unread, there is no badge: the current temperature stays in the colour of the worst alert (yellow, orange or red). With unread items or updates the badge stays, in that colour, holding their count; without a temperature it holds a 0. Alerts the feed lists for the coming days are read with the rest (it lists as far ahead as the country publishes, so that is as far as the app shows): on the first slide the `›` button takes the colour of the worst alert on any of the five forecast days (its arrow is white), and its tooltip says which day and what; on the forecast slide each affected day shows a warning triangle in place of its umbrella (whether or not rain is likely): solid in the colour of the day's worst alert, with a white exclamation mark, and hovering it shows the text of that day's alerts, as hovering the tray icon does. An alert in force now that runs into tomorrow counts for tomorrow. These colours are steady: only alerts in force now colour the first slide's values and pulse the tray icon.

### Package updates

- **Void package updates:** a system-wide `xbps-install -Mn -u` dry run twice a day by default (`interval=<hours>` in `[updates]`). Click the "Updates available" header to install everything. With [topgrade](https://github.com/topgrade-rs/topgrade) installed that is one run of its `system` step (on Void: `xbps-install -Su xbps`, then `xbps-install -u`) plus any other steps you list under `steps=`; every row shows the same live status and counts as done when its installed version changed. Without topgrade (or with `installer=xbps`) it installs one package at a time, each with its own status. A scan is skipped while an install is running. Scanning always uses the xbps dry run: topgrade can run updates but cannot list what is pending.
- **Topgrade summary:** when Install all ran through topgrade, its closing summary is shown in the popup under the updates: a `Topgrade · 14:32 · OK · 3 packages updated` header, one line per step such as `System update: OK`, and one line per package whose installed version changed, as `libfoo 3.2 -> 3.3` (the build revision `_1` is left off unless it is all that changed), then the same for tools whose own output says what they went from and to (Claude Code, and each rustup toolchain; others, such as Codex or the dependencies inside uv tools, are not listed), with a red `Not updated:` line for any package that did not change (a step reading OK only means it ran without error). A failed step is shown in red with its last output lines, which is usually the reason (a missing sudo rule, for example). A clean summary clears itself after a minute; one with a failure stays, and keeps the popup from auto-closing, until you click its header. Topgrade runs with English output forced (`LC_ALL=C.UTF-8`) so the summary can be recognised whatever the session language.
- **Orphaned packages:** on the same cycle as the update scan, when the popup is opened by hand and after an install finishes, `xbps-query -O` (no root needed) lists packages installed as dependencies that nothing needs any more. When there are some, an "N orphaned packages" row appears below the updates. Click it to get **Remove** (`sudo -n xbps-remove -o -y`), **Remove and clean the package cache** (also `xbps-remove -O -y`) and **Cancel**, with the packages that would go listed underneath; nothing is removed until you pick a Remove row, and the result shows on the row for a few seconds. To keep a package, mark it with `xbps-pkgdb -m manual <name>`. The row never counts in the tray badge, changes the icon colour, plays a sound or opens the popup by itself, and `orphans=false` in `[updates]` hides it.

### Tools

- **Timer:** a slide behind the "Timer" footer button with two modes, switched at its top left:
  - **Countdown:** a slider (0 to 2 h in 1-minute steps by default; the maximum and the step are configurable with `max=<minutes>` and `step=<seconds>` in `[timer]`, see below). The label shows the time left and, in brackets, the clock time it ends at (e.g. `4 Hours, 34 Minutes and 23 Seconds (15:11)`). It counts down against a fixed deadline on the boot clock, so time the computer spends suspended counts, keeps counting with the popup closed, and plays the notification sound twice at zero. The Timer slide closes by itself 2 seconds after you let go of the slider, as if you had clicked the Timer button (the popup stays open; grab the slider again within the 2 seconds and the slide stays too). If it ran out while the computer was asleep it does not ring late: the slide's label and the corner readout show a pulsing red `missed 3 hours 12 minutes ago` (like a breaking item) until you move the slider or click the readout. The end time is also saved in `state.json`, so restarting the app (or rebooting) does not lose a running countdown: it carries on with the time that is left by the wall clock. One that ran out while the app was not running does not ring late either; it shows the same `missed ... ago` readout (or rings, if it ended only a few seconds before the start).
  - **Schedule:** recurring actions instead of a sound, e.g. suspend the machine every night and lock the screen on weekday mornings (see "Scheduled actions" below). Add as many schedules as you like; each has its own time, days and action, set right in the slide and stored in `config.conf`. The popup is always tall enough for this slide, even with nothing unread. While the Timer slide is closed and something is counting, a small readout in the popup's bottom-right corner shows, one per line and right-aligned, the running countdown as `hh:mm:ss` and each enabled schedule as its action label and the time it next fires (`Suspend 23:59`; a schedule a day or more away also names the weekday, `Power off Mon 07:30`; a snoozed one shows its snoozed time). It updates every second, disappears while the slide is open, and lets clicks through to the list.
- **Launcher:** a "Launch" footer button opens a list of your own commands (the `[launcher]` section, `Label|command` per line); clicking one runs it detached through the shell and closes the popup. The list is read when you open it, so edits apply immediately.

### Connectivity

- **Offline indicator:** a red "Offline" banner appears under the weather bar when the internet stops working, and goes away when it is back.
  - **Detection:** a probe runs every 10 s and when the popup opens. It checks that a public address accepts a connection **and** that a hostname resolves, so a DNS-only outage (the link looks fine, but nothing with a name works) counts too. A failed probe is re-checked after 3 s, and a failing feed, weather or live-channel request triggers a probe at once (at most one every 5 s), so the banner shows up within seconds. It takes two failed probes in a row to go offline, so one dropped probe doesn't flash it.
  - **Cause:** hover the banner for what failed and since when: DNS lookups failing, the router answering but the internet being unreachable (provider or upstream), the router not answering, or no default route (the link is down). The same line goes to the debug log (`FLUX_TRAY_DEBUG=1`).
  - **Reset network button:** if `reset=<command>` is set in `[network]` (for example `reset=~/.local/bin/reset-network.sh`), the banner gets a "Reset network" button that runs it. It only runs when you click it; the button is disabled for 20 s while the connection comes back.
  - **While it shows:** left-clicking news items, saved items, feed headers, live channels and the "Updates available" header does nothing (and so do the menu's open buttons); right-clicking a news item still dismisses it (as does "Mark all read"). On the first successful probe the banner goes away and feeds, weather and live channels refresh immediately instead of waiting out their intervals.

## Requirements

- Python 3.12 or newer (older versions are refused at start), PyGObject (GTK3), pycairo, `feedparser`
- `xbps-install` / `xbps-query` for update detection (Void Linux only)
- `topgrade` (optional, `sudo xbps-install topgrade`) to install updates with it; see [Passwordless updates](#passwordless-updates-optional)
- `streamlink` and `mpv` for Twitch and YouTube Live streams; `mpv` also plays the podcasts, series, movies and music
- `libXScrnSaver` (optional) for the sleep timer of the Media section
- `requests` and `beautifulsoup4` for the built-in site plugin `fsonline_one` (and `sitefilme_com` while it is not parked) (`sudo xbps-install python3-requests python3-beautifulsoup4`); `imdb_charts` and `tmdb_charts` need neither
- `yt-dlp` for YouTube and other sites in the Media section, and for the playlists and saved songs of Music (`sudo xbps-install yt-dlp`), and `ffmpeg` so that it can join the best video and audio streams (without it yt-dlp takes the best single file), write the tags of a saved song (without it the song is saved without tags), and for HLS (`.m3u8`) streams from plugins
- A command-line audio player for the notification sound

```bash
sudo xbps-install -S python3-gobject python3-cairo python3-feedparser streamlink mpv
```

## Installation

```bash
git clone https://github.com/defaultpoi/flux-tray.git ~/projects/flux-tray
ln -sf ~/projects/flux-tray/flux-tray ~/.local/bin/flux-tray
flux-tray   # run once in the foreground to see any tracebacks
```

`./install.sh` does the `ln -sf` for you (`--autostart` also adds the autostart entry, `--no-autostart` removes it; `./uninstall.sh` undoes both and leaves your config alone). The launcher resolves the symlink, so updating is `git pull` and a restart of the app; there is no copy step.

Autostart: create `~/.config/autostart/flux-tray.desktop`:

```ini
[Desktop Entry]
Type=Application
Name=Flux Tray
Exec=/home/YOUR_USER/.local/bin/flux-tray
Terminal=false
```

## Configuration

Everything lives in `~/.config/flux-tray/`:

| File | Purpose |
|------|---------|
| `config.conf` | feeds, mute phrases, Twitch and YouTube channels |
| `state.json` | read/unread state, the Read later list, timestamps, cached updates and live channels, the end of a running countdown (safe to delete to reset, which also forgets saved items) |
| `media.json` | the Media section's episode lists, what is watched and what is downloaded |
| `state.json.corrupt`, `media.json.corrupt` | only if one of the two files above could not be read as JSON when the app started: the app moves it here, starts with an empty one and never writes over this copy (a later corrupt file replaces it). Repair it by hand and rename it back, or delete it |
| `notification.wav` | sound played on new items and when the timer ends (no sound if the file is absent); the single sound of new items is skipped while an mpv window is fullscreen, the double sound of a live update is not |

`config.conf` is INI-like:

```ini
[feeds]
# URL|display name|check interval in minutes|mute rules|read-later rules   (all but the URL optional)
https://example.com/feed.xml|My Blog|5
# Mute rules are field=value pairs separated by ;  -- e.g. hide every item of
# this feed that has the category "sports" or that this author wrote:
https://example.com/feed.xml|My Blog|15|category=sports; author=Some Author
# The fifth field takes the same rules and sends matching items straight to Read later:
https://example.com/feed.xml|My Blog|15||category=long reads
# G1line's news API (read as JSON, 30 items at a time; its region is the category):
https://g1line.ro/api/news.php|G1line|10

[mute]
# phrases (case and accents ignored), several per line separated by |; titles containing any are dropped
sponsored

[twitch]
# one channel name per line: channel|display name|quality|schedule  (all but the
# channel are optional and a field may be left empty; the display name is what the
# popup row and the player window call the channel, default the channel name;
# quality is a streamlink format such as 720p60, default "best"). Lines written
# before the display name existed (channel|quality|schedule) need an extra | after
# the channel.
# interval=<minutes> sets how often to check for live channels (default 15,
# minimum 1).
interval=15
# quality=<streamlink quality> for channels without their own; a comma-
# separated list is a fallback chain (first one that exists wins), e.g. 720p60
# if the stream has it, else 720p, else the best there is. Default: best.
quality=720p60,720p,best
somechannel
somechannel2|Some Name
weeklychannel|||wed 18:00-23:00
dailychannel|Daily Show|720p60|tue-sun 13:00-; sat 10:00-12:00

[youtube]
# one channel identifier per line -- whatever goes after youtube.com/, so
# either @handle or channel/UCxxxxxxxxxxxxxxxxxxxxxx (case-sensitive,
# unlike Twitch names). Optionally |display name|quality|schedule, same as [twitch].
# interval=<minutes> between live checks (default 15, minimum 5 -- each
# channel costs a full streamlink run).
interval=15
quality=720p,480p,best
@somehandle|Some Name
channel/UCxxxxxxxxxxxxxxxxxxxxxx|Other Name|720p60

[media]
# path=<folder> downloads go to (default ~/videos)
# interval=<minutes> between checks (default 60, minimum 10)
# ahead=<n> unwatched episodes kept downloaded per source and per podcast (default 2; 0 = only on a click)
# behind=<n> watched episodes whose files are kept per source; older ones go to the Trash (default: all are kept)
# grace=<hours> a watched movie waits before it is removed with its file (default 24; 0 = at once)
# sleep=<minutes> without a key or mouse input after which playback is paused (default: off; minimum 5)
# discovery=<source> [movie|series], ...: what the discovery list shows, e.g.
# discovery=https://www.imdb.com/chart/moviemeter/ movie, https://www.imdb.com/chart/tvmeter/ series
# (default: what the plugins that have a fetch_discovery function find on their sites)
# discovery_types=movies,series (comma-separated; default: movies,series)
# omdb_key=<key> (omdbapi.com) looks titles up for the discovery list and the hover preview;
# omdb_daily_limit=<n> requests a day (default 1000)
# tmdb_key=<API Read Access Token> (themoviedb.org) looks titles up too and lets tmdb-charts: sources be read
# engine=new: the library being built in its place (docs/MEDIA-PLAN.md): Discover, Track and Seen
# come from TMDb (needs tmdb_key) and what you do with them is kept in media.db. Watch is still
# the old one, and nothing is downloaded for a tracked title yet (default: engine=old)
# queue=<id of your TMDb list>: with engine=new, the list you edit on themoviedb.org. A title on it
# is tracked; a comment on it can say seen, or from S02E05 (where a show is to be started)
# One source per line: url|display name (optional)|order (optional)
#   url: an archive.org collection or item, a YouTube channel / playlist / video, or any
#        video RSS or Atom feed of a series (with |oldest); yt-dlp:<url> reads any other site yt-dlp supports
#   order: oldest (a series, from its first episode; the default for archive.org)
#          or movie (a single film: removed, with its file, once watched; see grace)
#          A source that starts at its latest episode (newest, the default for feeds) was a
#          podcast: those are read from [podcasts] now, and such a line here is not read.
path=~/videos
# screen=1366x768   (the video size to download, instead of the monitor's own)
# ytdlp=-S res:720 --cookies-from-browser firefox   (extra yt-dlp arguments, for every run)
https://archive.org/details/some-collection|Some Series
https://www.youtube.com/@SomeChannel/playlists|Some Series on YouTube|oldest

[catalogs]
# With engine=new: what Discover lists, one per line, source|display name (optional)|order (optional).
#   source: trending (TMDb's trending titles of the day, the default when there is no line here)
#           or list:<id> (a public TMDb list, or your own private one)
#   order: for a list, one of TMDb's, e.g. vote_average.desc (default: the list's own order)
# trending|Trending
# list:8721821|My picks|vote_average.desc

[podcasts]
# Podcasts, audio or video: one per line, url|display name (optional)|options (optional).
#   url: an RSS or Atom feed, a YouTube channel or playlist, or yt-dlp:<url> for any other
#        site yt-dlp supports. The newest episode that is not watched comes first; the first
#        time a podcast is read only its latest episode waits, the older ones count as watched.
#   options: keep=<n> unwatched episodes kept downloaded for this podcast (default: ahead= of
#        [media]; 0 downloads only when you click). Files go to path= of [media].
https://example.com/podcast.xml|Some Podcast
https://www.youtube.com/@SomeChannel|Some Channel|keep=1

[music]
# Playlists to play: one per line, url|display name (optional)|options (optional).
#   url: a YouTube or YouTube Music playlist, a SoundCloud set, a Bandcamp or Mixcloud page
#        (anything yt-dlp reads), a radio stream (an .m3u or .pls address, or stream:<url>
#        for a plain Icecast address), or a folder or .m3u file on this computer.
#        DRM services (Spotify, Apple Music, Tidal) cannot be played.
#   options: the words shuffle and loop (https://example.com/playlist||shuffle loop)
# path=<folder> where the songs you save with the heart go (default ~/Music/)
# path=~/Music/
# https://www.youtube.com/playlist?list=PLxxxxxxxx|Some Mix|shuffle
# ~/Music/albums|My albums

[weather]
# lat|lon for the weather bar (Open-Meteo, no key needed); the weather
# bar stays hidden until this is set
<latitude>|<longitude>
# interval=<minutes> between weather (and alert) refreshes (default 30, minimum 5)
interval=30
alerts=true

[highlight]
# Words that make a news item pulse when they appear in its title or one of its categories (default: breaking)
breaking|urgent

[network]
# Command behind the "Reset network" button on the Offline banner (no button if
# empty). It runs only when you click the button.
reset=~/.local/bin/reset-network.sh

[updates]
# interval=<hours> between package update scans (default 12, minimum 1)
interval=12
# installer= what Install all runs: auto (topgrade if it is installed, else xbps-install;
# the default), topgrade or xbps
# steps= topgrade steps to run, comma-separated (default: system); `all` runs every step
# topgrade finds, and a step that needs a sudo password fails instead of asking. The names
# are the ones `topgrade --help` lists under --only: lowercase with underscores, for example
# system, flatpak, shell (Oh My Zsh and the like), rustup, uv, claude_code, github_cli_extensions
installer=auto
steps=system
# orphans=false hides the row that offers to remove orphaned packages
orphans=true

[actions]
# Label|command lines the timer's Schedule mode can run (the built-in default,
# used when this section is empty, is Suspend and Power off).
Suspend|loginctl suspend
Power off|loginctl poweroff

[schedule]
# Managed by the popup's Timer > Schedule; you can edit it by hand too.
# One schedule per line: on|off, HH:MM, days, action label from [actions]
# (days: daily, weekdays, weekends or e.g. mon,wed,fri).
on|00:30|daily|Suspend
off|07:00|weekdays|Lock screen
# Shared by all schedules: seconds of warning (0 = none), minutes the Snooze
# button postpones, and the seconds after which a missed run is skipped.
warn=60
snooze=30
grace=120

[launcher]
# Label|command per line for the Launch button. Commands run through the
# shell (so ~, quotes and && work), detached, from your home directory.
Files|thunar ~
Update system|xfce4-terminal -e "sudo xbps-install -Su"

[timer]
# max=<minutes> caps the slider (default 120); step=<seconds> sets the
# arrow-key/scroll increment (default 60). Both optional.
max=120
step=60
```

### Per-feed mute rules

**The easy way:** right-click a feed's title. A small menu has a row of three buttons, **Open all N as tabs** (every unread item of that feed becomes a browser tab one after another and counts as read, as opening one does), **Website** and **XML**, and below it two lists built from the feed's items that are **still unread**: Categories and Authors, each name with how many of those items carry it (dismiss or read some and the lists shrink accordingly). Every name has two buttons. **Mute** adds it to that feed's mute rules and hides the unread items it matches right away. **Later** adds it to the feed's read-later rules and moves the unread items it matches to Read later right away; new items that match go there as they arrive. A second category joins the same rule (`category=cat1, cat2`). The menu opens on the side of the title with more room and scrolls when the popup is short. To undo a rule, edit its line in `config.conf`. Items fetched before this version don't carry their categories, so they don't appear in the lists and stay until dismissed. Hover a news item to see which categories and author it has.

**By hand:** the rule syntax is below.

The fourth field of a `[feeds]` line mutes items of that feed by one of their fields, not just by words in the title. The fifth field has exactly the same syntax but sends matching items to Read later instead of hiding them (leave the fourth empty to use only the fifth: `url|name|5||category=long reads`). A rule is `field=value`; a comma lists several values for one field (`category=a,b,c`), and several rules are separated by `;`. An item is muted if **any** value of **any** rule matches. A muted item is marked read and never shown.

```ini
https://example.com/feed.xml|My Blog|15|category=sports,golf*; author=Some Author
```

- **Fields:** `category` (also `tag`/`tags`; a feed item with several `<category>` elements matches if any one equals the value), `author`, `title`, `summary`, `link`, or any other field the feed parser exposes for the item.
- **Commas:** `category=a,b,c` is the same as three separate `category=` rules. If a value itself contains a comma, write `\,` (e.g. `title=*Smith\, John*`).
- **Matching:** the whole value must match, ignoring case and accents (so `cafe` also matches "Café"); `*` and `?` are wildcards, so `category=*sports*` also catches "winter sports", and `title=*sponsor*` is a title substring rule for one feed only.
- **To see what to put:** open the feed address in a browser and look at the `<category>` elements of an item, or `<dc:creator>` for the author.
- **Not retroactive:** a rule written by hand applies to items fetched from now on; anything already in your unread list stays until you dismiss it. (The menu's Mute and Later buttons also act on the unread items at once.)

### Scheduled actions

Timer > Schedule runs one of your `[actions]` at a time of day, on the days you pick, with no cron job, `snooze` loop or other service involved (this replaces a script such as `snooze -H0 -M30 loginctl poweroff` in a `while` loop).

- **Several schedules:** the selector at the top of the slide lists them (`00:30 daily · Suspend`, with "(off)" on disabled ones); `+` adds one (off by default, so it can't surprise you) and `−` removes the selected one. A schedule is one line in `[schedule]`: `on|00:30|daily|Suspend`.
- **Controls** (for the selected schedule): the "On" checkbox, the time (hours and minutes), the action (from `[actions]`), and a Mo..Su button per day (at least one stays selected). Changes are saved to `config.conf` immediately, and edits made to the file by hand are picked up within a second.
- **Warning:** `warn=` seconds before a run (60 by default; `warn=0` for none) the notification sound plays, the popup opens, the tray icon flashes a red "!" and a red bar reads "Suspend in 42 s" with two buttons:
  - **Cancel** drops that run (the schedule's next run still happens).
  - **Snooze N min** postpones that run by `snooze=` minutes (30 by default). Pressing it again postpones further. The Snooze button in the slide does the same for the selected schedule before the warning starts.
  - If two schedules warn at once, the one that is due first is shown; each is handled separately.
- **Late runs are skipped:** the app only acts within `grace=` seconds (120 by default) of the scheduled time. If the machine was asleep or off at that moment, or you enabled or edited the schedule after the time had passed, that run is dropped instead of firing late. A run is never repeated after a wake-up.
- **Time:** the system's local clock, DST included. Every handled run is recorded in `state.json`, so restarting the app doesn't repeat it. Editing a schedule's time, days or action starts it afresh.
- **Actions:** any command works (`Lock screen|loginctl lock-session`, `Hibernate|systemctl hibernate`, ...); a schedule refers to it by label. A label that no longer exists is shown flagged in the slide and nothing runs.
- **From the first single-schedule version:** a `[schedule]` section with `enabled=`, `time=`, `days=` and `action=` lines is still read as one schedule, and is rewritten in the new format the first time you change anything in the slide.

### Channel schedules

A schedule limits live checks to the times a channel is expected to stream, so you aren't polling it around the clock. It is the third `|` field of a channel line (leave the quality empty to skip it: `channel||wed 18:00-23:00`).

- A schedule is one or more windows separated by `;`, each `[days] HH:MM[-HH:MM]` (`:` or `.` between hours and minutes).
- Days: `mon`...`sun` (or full names), ranges such as `tue-sun` (they may wrap, `fri-mon`), lists such as `mon,wed,fri`, `daily`, `weekdays`, `weekends`. Leave the days out for every day; leave the time out for the whole day.
- No end time means until midnight. An end earlier than the start runs past midnight into the next day (`fri 22:00-02:00`).
- Times are the system's local time (DST included). The app reads the system clock itself, so it needs no extra service or dependency.
- Inside a window the channel is checked at the normal `interval=`, and once right when the window opens. A channel that is live when its window ends keeps being checked until it goes offline. An unreadable schedule is ignored (the channel is then checked all the time).

## Passwordless updates (optional)

Nothing in a tray app can type a password, so installs must be allowed in sudoers or they fail immediately.

**With topgrade** (the default once it is installed) the `system` step runs `sudo xbps-install -Su xbps -y` and then `sudo xbps-install -u -y`. One command that writes a rule for exactly those two, checks it with `visudo` and only then installs it:

```bash
t=$(mktemp) && echo "$USER ALL=(root) NOPASSWD: /usr/bin/xbps-install -Su xbps -y, /usr/bin/xbps-install -u -y" > "$t" && sudo visudo -cf "$t" && sudo install -m 440 -o root -g root "$t" /etc/sudoers.d/zz-flux-tray; rm -f "$t"
```

This rule only allows upgrading what is already installed; it cannot install arbitrary packages. Other steps (for example a system-wide flatpak update) need their own rule, or they fail instead of asking. If `doas` is installed, topgrade prefers it over `sudo`; set `sudo_command = "sudo"` under `[misc]` in `~/.config/topgrade.toml` to pin it.

**Without topgrade** (`installer=xbps`, or topgrade is not installed) installs run `sudo -n xbps-install -Su -y <pkg>`, which fails immediately if a password would be needed. Allow it with a scoped rule:

```bash
sudo visudo -f /etc/sudoers.d/zz-flux-tray
```

```
YOUR_USER ALL=(root) NOPASSWD: /usr/bin/xbps-install -Su -y *
```

The `zz-` prefix matters: sudoers uses the last matching rule, so the file must sort after anything that might override it.

**Security note:** the xbps rule lets any process running as your user run `xbps-install -Su -y` (and so install any package) as root without a password, not just this app. The topgrade rule is much narrower, which is a reason to prefer it.

**Removing orphaned packages** runs `sudo -n xbps-remove -o -y` and, with the cache option, `sudo -n xbps-remove -O -y`. Without a rule they fail at once and the row shows "Failed". One command that writes a rule for exactly those two:

```bash
t=$(mktemp) && echo "$USER ALL=(root) NOPASSWD: /usr/bin/xbps-remove -o -y, /usr/bin/xbps-remove -O -y" > "$t" && sudo visudo -cf "$t" && sudo install -m 440 -o root -g root "$t" /etc/sudoers.d/zz-flux-tray-remove; rm -f "$t"
```

To run every topgrade step interactively, put it in the Launch list, for example `Topgrade|xfce4-terminal -e topgrade` under `[launcher]`.

## Design notes

- The popup is a borderless `Gtk.Window` that is destroyed and rebuilt on every manual open (an auto-open while it is already showing just refreshes the list). This avoids stuck-size bugs; do not make it persistent or call `resize()` on it.
- Destroying the popup does not destroy the rows of the accordions (Watch, Discover, Track, Podcasts): the lists hold the rows, the accordion holds the lists and the buttons' handlers hold the accordion. `show_popup` therefore calls `dispose()` on each accordion before it destroys the window; a new list of rows that an object of its own owns needs the same. Without it every rebuild kept its rows, about 8 MB with 250 Discover titles.
- Package updates are system-wide rather than feed-based, because GitHub's atom feed is a sliding window and version bumps get missed.
- Threading: `lock` guards state, `_check_lock` RSS cycles, `_xbps_lock` xbps scans and installs, `_twitch_lock`/`_youtube_lock` their respective live-channel checks. All GTK mutations from threads go through `GLib.idle_add`.
- A failed xbps scan or Twitch request keeps the previous state; failed scans back off exponentially up to the normal update interval.
- The install timeout kills the whole process group (`sudo` and the `xbps-install` it forked).

## Known limitations

- `Gtk.StatusIcon` is deprecated upstream but still works on XFCE and most X11 panels; the app silences its deprecation warnings. If a future GTK drops it, the tray icon will need porting to an AppIndicator (which would replace the popup with a menu).
- Twitch's GQL API is unofficial and undocumented; it can break without notice.
- YouTube Live detection depends on streamlink's own YouTube plugin staying current with YouTube's changes; a channel's liveness check takes a few seconds (full streamlink extraction), unlike Twitch's near-instant batched check.
- Update detection and installs are Void-specific.
- Music has no next, previous, volume or media keys of its own: click another song to jump, click the playing song to pause, use the sound mixer for the volume. A popup that is opened with an empty news list shows a short Music list (about two rows) that scrolls: the window keeps the size it opened at.

## Project layout

```
flux-tray              launcher (symlink it into ~/.local/bin)
flux_tray/
  app.py               FluxTray (assembled from the mixins below), signals, main()
  constants.py         constants shared by several modules
  config.py            config.conf: creation, every section reader, the single writer
  state.py             state.json load/save
  rules.py             item ids and ages, mute rules, highlight words, tooltip details
  windows.py           day/time windows for per-channel live schedules
  schedule.py          recurring timer actions: parsing, saving, occurrence maths
  network.py           connectivity probes and diagnosis
  updates.py           the xbps dry run and its parser
  live.py              Twitch/YouTube live checks and formatting
  playback.py          one persistent mpv fed by streamlink
  music.py             [music]: reading playlists, what media.db keeps of them, saved songs (no GTK)
  tmdb.py              TMDb: trending, lists, a title's details, the genre names (no GTK)
  omdb.py              OMDb: the IMDb rating and the rest by IMDb id, the daily limit kept in the db (no GTK)
  library.py           the library: titles, catalogs, marks, the queue list's words and events, what media.db keeps (no GTK)
  audio.py             the second mpv that plays music, with its own socket (no GTK)
  weather.py           Open-Meteo, MeteoAlarm, weather glyphs
  desktop.py           sound, fullscreen detection, editor, launcher
  links.py             opens feed links only when they are http(s) addresses
  fileutil.py          write_atomic: a file replaced whole, through a temp file of its own
  gi_env.py            the GObject-introspection imports, in one place
  ui/                  mixins: feeds, live, media, library, podcasts, music, weather, updates, timer, icon, connectivity, popup
tests/                 one test file per module, plus facade.py, helpers.py and run_stubbed.py
tests/golden/          the popup's widget tree for each scenario, and the script that makes it
docs/                  FEATURES.md (what each test pins), ARCHITECTURE.md, DESIGN.md, STATUS.md (what is verified), BACKLOG.md (what is open),
                       HISTORY.md (older per-change evidence), WORKFLOW.md (running things in a session), GOTCHAS.md, XFCE-VALIDATION.md
addons/media-plugins/  the site plugins (fsonline_one, imdb_charts, tmdb_charts; _sitefilme_com is parked)
tools/                 check.sh (CI's checks in one command), mutate.py (break the code on purpose, see a test fail)
AGENTS.md              where an assistant starts
install.sh, uninstall.sh
```

Pure logic (parsers, config readers, schedule maths) lives in the top-level modules and never touches GTK; everything that builds or updates widgets is in `ui/`.

## Tests

```bash
python3 -m unittest discover -s tests -v   # real PyGObject (needs PyGObject and feedparser)
python3 tests/run_stubbed.py               # GTK replaced by mocks; both must pass
tools/check.sh                            # pyflakes and both of the above, with the output cut down (makes .venv on the first run)
```

`tests/test_golden_popup.py` compares the real popup's widget tree with the files in `tests/golden/` (it needs a display, so run the first command under `xvfb-run -a`), and `tests/test_parity.py` checks that every feature in `docs/FEATURES.md` still has its tests; see `CONTRIBUTING.md`. CI runs both modes on every push. Tests refer to the code through `tests/facade.py`, one namespace over the whole package: reading `rt.name` returns the value from the module that defines it, and `mock.patch.object(rt, 'name', ...)` rebinds it in every module that imported it, so a patch reaches the code under test wherever it lives. That only works while a name means one thing, so the facade refuses to build when two modules bind the same name to different objects (for example `import datetime` in one and `from datetime import datetime` in another): every test module then fails to import, with the name and the modules in the message. Rename one of them or import both the same way.

## License

MIT, see [LICENSE](LICENSE).
