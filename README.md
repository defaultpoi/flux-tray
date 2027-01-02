# flux-tray

Flux Tray is a personal tray application for XFCE on Void Linux, written for Python 3.14 or newer and GTK3 and for no other setup. It takes in what several services have to say (news feeds, Twitch and YouTube live channels, weather and its alerts, podcasts and series, package updates), keeps track of it, and shows it in one tray icon and one popup. What is muted, saved for later, highlighted or checked, and when, is decided by rules of your own in `config.conf`; what the app does and does not do yet in that respect is in [docs/DESIGN.md](docs/DESIGN.md).

Working on it with an assistant? Start with [AGENTS.md](AGENTS.md).

## Features

### Tray icon, popup and feeds

- **Tray icon** with these states:
  - nothing unread: the current temperature
  - green disc with their number: unread news
  - red disc with their number: package updates available
  - a weather alert in force: the temperature, or the disc with the number, takes the alert's colour (yellow, orange or red); nothing blinks
  - while a song plays or is paused, its tooltip begins with the song (`♪ Artist - Title`), the playlist with the place in it and the length, and a heart line; a **right click** on the tray icon then saves the song (as the **♥** in the popup does, and tries again when saving failed; it never takes a song off the list). With nothing to save (nothing plays, a radio or a file, a song already saved) a right click opens the popup, as a left click does

  Live Twitch and YouTube channels are deliberately not counted in the badge.
- **Popup list** grouped by feed. Left-click a row to open it and mark it read, right-click a row to mark it read only, click the bookmark icon in front of a row to save it for later (see Read later), click a feed header to mark the whole feed read, right-click it for the feed menu (below). Resting the pointer on a news item opens a window beside the popup (see News window). An entry that a feed edits after the app has seen it (its `updated` time moves on) comes back as an unread item marked `🔴 LIVE`, listed first, with a second notification sound; an entry is announced as updated at most once an hour, so a feed that stamps every entry with the time it was fetched does not announce them all at every check, and a feed that gives its entries no `updated` time never does. The popup auto-opens on new items and does not hide when it loses focus (click elsewhere, switch windows): it closes when the last unread news item is read (with no package update left; read-later items do not hold it open), on a right-click on an empty part of it, on Escape, on a click on the tray icon, and when you start a stream, a command or a media item from it. While the Movies accordion is open it does not close on its own (see "The popup" below). If it is already open when something new arrives, the list is updated in place (scroll position and an open Launch list are kept).
- **Keyboard:** **Right Shift + /** opens the popup from any window and closes it again. Opened this way it holds the keyboard, so nothing you type goes elsewhere, with the first news row highlighted and its preview (the window a resting pointer shows) beside the popup; the preview follows the highlight. **↑ ↓** move through the news and Read later rows and go round at the ends (**↓** also dismisses the unread row it leaves, as a right click would, so reading down the list clears it; **↑** dismisses nothing and **↓** leaves a Read later row where it is), **←** opens the window with the whole article in place of the preview (**←** again closes it), **Space**, **PgDn** and **PgUp** scroll whichever shows, **→** saves an unread story to Read later and goes on to the next, and takes a Read later one off that list, **Backspace** brings back the story last dismissed or saved (with ↓, →, a right click or the button in front of a row: the last 20, until the app restarts, also after the popup has closed; open it again and press it), **Enter** what a left click does, **Esc** closes the article window, then the popup. It lets go of the keyboard when it closes, when the pointer leaves it and when you click into a box you type in. A popup that opened by itself takes only **↓**, and only while it lists unread news, so what you are typing goes on to your window (**↓** does not reach other programs meanwhile). The first **↓** gives the popup the keyboard and highlights the first row without dismissing anything; from there the keys are as above. Once it has let the keyboard go it does not listen for **↓** again; Right Shift + / closes it, a second press opens it for the keys. A popup you open from the tray icon takes no key. **Left Shift + /** types `?` as ever; Right Shift + / no longer does, in any program. If another program holds Shift+/, the log says so. X11 only.
- **News window:** put the pointer on a news or Read later row and a window opens beside the popup at once, in larger text than the list's, with the picture, the whole title, the author under it, the text the feed sends and the categories. It goes when the pointer leaves the row. It is as tall as its content needs, up to 70% of the screen; a text longer than that is cut off until the window is kept. What the window has to download or look up (a picture not there yet, a package) starts once the pointer has stayed a fifth of a second on the row. Without a picture from the feed it shows the one the item's page names for link previews, for which the top of that page is downloaded (not for GitHub, Reddit or a front page). The pictures of the rows the popup lists (the first 40 unread and the first 40 saved) are downloaded in the background, whether or not you rest the pointer on them, so the window has its picture as it opens (not offline). A **middle click** keeps it: it then scrolls, has **Open in browser** (as a left click on the row, so the item leaves its list) and **✕**, and downloads the item's page to show the whole article. A second middle click, ✕ or closing the popup closes it. Reading there does not mark the item read. The page's text replaces the feed's only when it is longer; else a line says why (`The page gave no more text than the feed.`, `The page could not be loaded: HTTP 403.`). GitHub and Reddit items, and links to a site's front page, show the feed's text and download nothing. Text and pictures are kept in memory, not on disk. The appeals for money that G4media and Biziday put inside their articles are left out, and so is Biziday's `Foto: …` credit line.
- **Void package commits:** with the feed `https://github.com/void-linux/void-packages/commits/master.atom`, the news window also says what a commit means on this computer. For `name: update to X` with `name` installed: the entries of its changelog above your version (`Changes since 1.1.5`), or `You have X`. The commit message is shown only for what it says beyond its subject line. Release notes taken from GitHub lose the commit hash that starts a line. Without a changelog address in the package: its description and homepage. Where your version cannot be found in the changelog (about 3 in 10 of the files tried), it says so. For a package you do not have, `New package:` rows included: its description and homepage. A **left click** on the row of a package that is not installed opens its homepage instead of the commit (the commit is still there through a middle click and **Open in browser**; the item counts as read, as any click does). A kept window has **Open changelog** or **Open homepage**; the item stays unread. Offline nothing is added. The lookup happens when the window opens: `xbps-query` for what is installed, a download of the changelog or of the package's template on GitHub. A package of which only subpackages under other names are installed counts as not installed.
- **Updates available:** resting on a row, or a middle click, opens the same window for that update, with or without the feed: `Changes since X`, the homepage where the package names no changelog, or that it is only a rebuild. It needs an update check made by this version: press **Refresh** once after updating Flux Tray.

  The whole article needs [trafilatura](https://pypi.org/project/trafilatura/), which Void does not package. One command puts it in the virtual environment the app looks in, with no change to how the app is started; without it the window shows the feed's text and says so:

  ```bash
  python3 -m venv --system-site-packages ~/.local/share/flux-tray/venv && ~/.local/share/flux-tray/venv/bin/python -m pip install trafilatura
  ```

  Each article is read by a process of its own, so the memory the library takes (about 45 MB) is given back.
- **Breaking news:** a news item whose title, or one of whose categories, contains the word "breaking" (whole word, any case, accents ignored) pulses a light red in the popup until you read or dismiss it; the categories are the ones listed in the item's window beside the popup. The words are configurable: put them under `[highlight]`, one per line or separated by `|` (for example `breaking|urgent`); with no `[highlight]` lines the default is `breaking`.
- **Feeds:** per-feed check intervals, custom display names, mute phrases (global, in `[mute]`) and per-feed mute rules (see below). Items older than 24 h are silently marked seen the first time they are seen. A feed that fails to load is retried after 2 minutes rather than a full interval, and feeds are not polled while offline. A feed whose server says when it changed (ETag, Last-Modified) is only downloaded when it did. At most 500 unread items are kept; the oldest beyond that are dropped (they stay marked as seen and never come back). The feed sections appear in the order of the `[feeds]` lines in `config.conf`, whichever feed has the newest item, so reading an item never moves a feed; reorder the lines to reorder the sections.
- **G1line:** the news API of g1line.ro is not RSS, and has its own reader: put `https://g1line.ro/api/news.php|G1line` in `[feeds]` (the name is the header; the address is recognised as it is written, and a feed at any other address goes through feedparser as before). Each read asks for the 30 newest items. A row reads `source: title`; a left click opens the source's own page; the window beside the popup shows the whole title, the picture, the summary and the region as a category (so `category=Europa` in the fourth or fifth field mutes it or sends it to Read later). The API gives a day and no time, so its items carry no date and the 24 h rule above does not apply: the first read shows all 30, later reads only what is new. Summaries are kept in memory, not in `state.json`: after a restart they come back with the first check, and only for what the API still lists.
- **Read later:** the bookmark icon in front of a news item moves it from the unread list to a separate **Read later** list under the feeds. It is not counted in the tray badge, never changes the icon, plays no sound and does not open the popup. Left-click a saved item to open it (it leaves the list), right-click it or use its minus icon to remove it without opening. Left-click the **Read later** header to open every saved item as a browser tab, one after another, newest first; they all leave the list, as opening one does (offline the click does nothing, like the other news headers). Saved items are kept in `state.json` until you open or remove them. A feed's right-click menu can also make a category or an author **send new items straight to Read later** (see Per-feed rules); an item that matches both a mute rule and a read-later rule is muted.

### Live streams

- **Twitch:** live channels are polled (every 15 minutes by default, `interval=` in `[twitch]`; optionally only during per-channel schedules, see below) through Twitch's unofficial GQL API (no app registration), in batches of 20 channels. Rows read `<name> - <category> - <viewers> - <elapsed>`, where `<name>` is the channel's display name from the config (the channel name when it has none) (e.g. `channel - Chess - 283 - 3h 21min`; the stream title is the tooltip), and the bullet turns into a play triangle on the channel that's playing. Click a row to play it with `streamlink` and `mpv` at the configured quality (default `best`); the popup closes, and a second click on another channel reuses the same maximized mpv window. If either binary isn't installed, or launching fails, it opens the channel in your browser instead.
- **YouTube Live:** live channels are polled (every 15 minutes by default, `interval=` in `[youtube]`; same per-channel schedules) via `streamlink --json <channel>/live` per channel -- no API key, and the same extraction path used for actual playback, so the check can't disagree with what clicking the row does. There's no keyless batch API for YouTube, so this is one streamlink call per channel (heavier than Twitch's single batched request). Shares the same "Live now" list, quality config, and browser fallback as Twitch. Viewers and elapsed time come from one extra request to the live page for each channel that is live (best effort: if YouTube doesn't give them, the row simply omits them).
- **Player window titles:** mpv's title is `<Site> · <name> · <stream title>` for both platforms, with the configured display name when the channel has one and otherwise the name the platform gives. Emoji are left out of the stream title (text in every script stays).
- **Cycling live channels:** while a stream is in the mpv window, **Right** and **Left** play the next or previous channel that is live (as of the last check, Twitch before YouTube, wrapping round), unless it is the only one. The keys are an input section that the app holds over its own connection to mpv: when the stream is replaced by a file, or the app ends, mpv's own Left and Right (seeking) are back.

### Podcasts, series and films

- **Podcasts** (`[podcasts]` in `config.conf`, one per line: `source|display name|options`): an RSS or Atom feed with audio or video enclosures, a YouTube channel or playlist, or `yt-dlp:<url>` for any other site yt-dlp reads. A podcast is read newest first: the first time it is read only its latest episode waits and the older ones count as watched, and an episode that appears later is new and plays the notification sound, unless an mpv window is fullscreen (nothing else happens). A YouTube episode its author has put there but not made public yet (YouTube says *Unavailable videos are hidden*; yt-dlp lists it with no title) is left out until it has its title: it has no row, is not new and is not offered to mpv, and when it is made public it is new and plays. A feed is asked whether it changed (its ETag and Last-Modified are kept in `media.db`, next to `state.json`) and is not read again when the server says it did not; a server that refuses, or a page that is no feed, shows as the error of the row. `keep=<n>` in the options is how many unwatched episodes stay downloaded for that podcast (without it `ahead=` of `[movies]` decides; `0` downloads only when you click). The files go to `path=` of `[movies]` as `<Podcast>/<Podcast> - <date> - <Title>.mp3`, and a finished file that is already there under that name is used, not downloaded again. A podcast is never looked up on TMDb or OMDb. Click its row to play the newest unwatched episode (from where you stopped), with the downloaded ones behind it as a playlist, or to download it first. **`mode=stream|save`** (its own line in `[podcasts]`, like the one of `[movies]`: `stream` is the default, a value that is neither word is `stream` and the log says so once, an edit needs no restart) says how the episodes are played: in `stream` nothing is downloaded and a click plays the newest unwatched episode from the address the feed gives it (for a YouTube channel, a playlist or a `yt-dlp:` line, from the page of the episode), from where you stopped, with the next `keep=` (else `ahead=`) unwatched ones in mpv's list behind it under their own titles (`keep=0`: just that one); mpv goes on to the next by itself, an episode played through is marked watched and one stopped part-way keeps its place, as for a file. The row says `ready` (hover `Click to play from its address`) and, when mpv is not installed or would not play it, `failed` with one sentence in its hover until the popup is built again. In `stream` the downloads that wait are dropped (the one that runs finishes) and files already on disk are neither played nor removed by it; `save` is what it was. A YouTube or `yt-dlp:` podcast is streamed through mpv's own yt-dlp, which reads each page when mpv reaches that entry (so a click waits for yt-dlp for a moment, and an entry far down the list does not go stale): it is asked for what a download asks for, the best video no taller than the screen and the subtitles of the video, or the auto-generated captions of the language when it has none, and for what `ytdlp=` of `[movies]` says on top (those win; mpv takes only long option names, so a short one other than `-S -f -4 -6 -N -r -R -u -p -2 -n` is left out, with its value, and named once in the log, never with its value). It runs the yt-dlp the app finds, in `~/.local/bin` too, and the row says how to install it when there is none. When mpv cannot get an episode (a dead address, a page yt-dlp cannot read) it goes on to the next one; that episode stays unwatched and its row says `failed` (hover `mpv could not get this episode`) once it is the next one again, until you click it or restart the app. **Podcasts that were in `[movies]`** are not read there any more: the Podcasts accordion names the lines left in `[movies]` in a notice (the log does once) and you move them to `[podcasts]` by hand. What was watched is not carried over: each podcast starts again at its latest episode.
- **Series and films** (the Movies accordion; its header reads `Movies (6 - 20)`: the rows of Watch, then those of Find, and just `Movies` while both are empty; needs `tmdb_key=` in `[movies]`, the *API Read Access Token* of themoviedb.org, the short *API Key* is not used; `omdb_key=` adds the IMDb rating, which the app asks once a day for each title Find lists (at most 100 titles a check; the last tenth of the day's requests, up to 100, is kept for the hover), and judges the foreign titles of Find's trending, below; a notice at the top of Find says when the day's requests are used). What you track and what you did with it is kept in `media.db`. The accordion has four tabs, *Watch*, *Find*, *Track* and *Seen*, on one line. **Find** lists what `[catalogs]` names, each line `source|display name (optional)|order (optional)`: `trending` (TMDb's trending titles of the day, about 60, the default when there is no line) or `list:<id>` (a public TMDb list, or one of your own that is private; its order is its own, or TMDb's `vote_average.desc`, `release_date.asc`... if the third column says so); a title that is not out yet is listed with the day it comes out, and a trending title shows a green **▲n** or a red **▼n** for the places it last moved. The second line of a row of Find, Track and Seen starts with a tag, `MOVIE` in amber or `SERIES` in blue. A bar above Find's list narrows it: a switch (*All*, *Movies*, *Series*) and a *Filter* button, whose popover has a genre (one, of the titles of the kind the switch has; a show's *Action & Adventure* counts as *Action* and as *Adventure*, *Sci-Fi & Fantasy* as *Science Fiction* and as *Fantasy*) and a minimum of stars (6, 7, 7.5 or 8: the number the row shows: IMDb's once OMDb has answered for the title, TMDb's until then; a title that shows none, such as one not out yet, is hidden by a minimum) and a sort (the catalog's own order, or the most stars first with a title that shows none last). What is set applies at once; `12 of 20` says how many are listed; the counts of the tab and of the header stay those of the whole list; the filter and the sort are kept until the app restarts. After the *Filter* button a search box looks up TMDb: type a title and press Enter, and Find lists what TMDb found (the first page, up to 20) instead of the catalogs until the box is emptied; *Movies* and *Series* ask TMDb for that kind, the genre, the stars and the sort narrow the result too, a title already in Track or Seen is left out with a line saying how many, and the text and the result are kept until the app restarts; a click, a middle click and a right click work as on any row. The popup never takes the focus of the window you work in, so the box takes the keyboard while you click into it and gives it back on Enter or Escape (Escape first clears the box, a second one closes the popup), when the pointer leaves the popup and when the popup is hidden; the box is off without a `tmdb_key`. Track has the same switch, with `1 of 2` while it narrows. A trending title whose original language is neither Romanian nor English is listed only when IMDb gives it at least 8.0 from at least 10,000 votes: with `omdb_key=`, the check asks OMDb for each such title after it has read the catalog (TMDb's details first, for the IMDb id; again after a week), and until a title is rated it is not listed (so with no key, with OMDb out of reach or with the day's limit used, no such title is), and neither is one OMDb has no rating for. The titles of your own `list:<id>` lines are not judged. A row reads the title, then `movie` or `series`, the rating and the genres. A **left click** tracks a title (it is in Track), a **middle click** plays it from its site without tracking it (*watch now*: a film plays, a show plays its first episode as a preview; the row says `Looking…` meanwhile and one sentence if no source has it or it fails, until the popup is built again; nothing is saved or marked and the title stays in Find), a **right click** makes it seen (it is in Seen, which lists what you passed over or stopped tracking, in alphabetical order; a click on a Seen row tracks it again, except a favourite film's: see the heart below). **Favourite films:** a film has a heart, `♡` or `♥`, at the end of its row in Watch and in Seen (a show has none, nor has a row of Find or Track); a click makes it a favourite and another takes the heart off. A favourite film is downloaded at the next check (while it is, its row in Seen starts its second line with the percent, `queued` or `failed`, as a Watch row says it, and the reason is in the tooltip); watched through, it goes to Seen and keeps its file, so that it can be played again. Above Seen's list a switch, *All* or *♥*, narrows it to the favourite films, the one played least recently first (one never played, by the day it was made a favourite); each row says how often and when it was played, and `1 of 3` shows on the right while it narrows; the counts of the tab and the header stay those of the whole list. The switch is kept until the app restarts. A click on a favourite's row plays the film again (see Films below). Taking the heart off a film in Seen that has no file leaves nothing of it but the mark. `queue=<id of your TMDb list>` makes the list you edit on themoviedb.org your Track and Seen: a title on it is tracked, its comment may say `seen` (the title is seen, and stays so if the app's data is wiped) or `from S02E05` (where a show is to be started), and a title taken off the list stops being tracked. The catalogs are read every six hours and the queue list at every check; the rows of Find, Track and Seen are made when their tab is first shown, so opening the accordion is quick. No `tmdb_key`, a key TMDb refuses or a list it cannot read are said in a notice at the top of Find (never with the key), and what was kept stays. **Hovering** a title shows its poster, ratings, genre, runtime, cast, plot... (asked of TMDb and OMDb when you first hover it, tracked or a week old), with TMDb's attribution at the bottom and a *Rated* row (R, TV-MA) where there is one. Caches (`media.db`, `posters/`) sit beside `config.conf`; the posters are safe to delete.
- **Tracking:** a tracked title is looked for on the sites of the providers (below): every provider that can `find` is asked whether it has the title, with the ids TMDb gave, at every check until one has it (a title that is not out yet is not looked for). Track says where it stands: *out on a date*, *looking for a site*, the last check failed (with why), or where it is followed, from which episode, whether it ended or was cancelled and when the next episode is due. A series is followed as new episodes appear (TMDb says when to look: around its next air date, daily otherwise; weekly once it has ended and the site has every episode TMDb counts, with subtitles); a film a site has no episode for stays in Track until it has. A series has a **Start from…** button in Track, to begin it at a season and an episode instead of the first: the episodes before it are skipped, not downloaded, announced or counted, and the start is that episode itself. The popover checks the numbers against what TMDb says of the seasons and tells you why not (the show has two seasons, season 2 has 8 episodes, season 0 is the specials); *From the beginning* takes it away and gives back only what it had skipped. *Stop tracking* (a right click on the title's row in Track, or in the menu of its row in Watch) sends the title to Seen, stops its downloads and keeps what was downloaded, so tracking it again goes on where it was.
- **Checking:** every hour by default (`interval=<minutes>`, minimum 10), and again as soon as the network is back; a pass over the tracked titles follows every check and every new title tracked. A site that cannot be read keeps what is known of the title and says why in its row; the others go on.
- **Playing:** a click on a row of Watch plays the title's next episode to watch in mpv, from where you stopped: from its file when it is on disk, else from its provider's site, with nothing saved. For the site the row says `Looking…` meanwhile (a browser window, for a film that needs one, says `opening browser` and `press play`) and then `playing`, and one sentence is in the hover of the row, which says `failed`, when it cannot be done (no source, the site would not answer, mpv is not installed); a stream whose video the server will not give mpv fails once, it is not run through piece by piece; a click tries again. The latest click wins: play something else while the site is asked (another title, a file, a live channel, music) and what the site then gives does not play over it; pressing play in its browser window counts as a click, and clicking the row again makes it the latest. mpv's playlist then holds the episode before the one that plays and the one after it, watched or not, so that *previous* (`<`) and *next* (`>`) work, from one season to another too. They are put in right after the click, the one ahead first (the file of one that is on disk, else what its provider gives, with its headers and subtitles). An episode stops at its end and mpv closes there, so nothing rolls on through a night; *next* in mpv (`>`) goes on to the following one, which is then watched as the first was (an episode you leave with *next* counts as watched, however little of it you saw, except within its first two seconds). An episode that does not load is passed over by mpv for the next one, and is not counted as watched. An episode that was watched plays again without marking anything, and the one you left keeps its place and stays to watch. One that needs a browser window, or that its site would not answer for, is not listed, and nothing further away takes its place (the log says which kind of error, never the address): close mpv and click the row. `ahead` and `behind` do not change the list. A right-click on the row has **Open in browser** (the episode's page). The browser window passes over a stream under two minutes long (a player's refusal still) and stays open for the video. A `mode=` or `grace=` line left in `[movies]` is not read.
- **Downloads:** only a favourite is downloaded. Click the ♡ of a film and it is downloaded at once; click the ♥ and the download stops and the film's files go to the Trash. A film is saved as `Title/Title.mkv` (or `.mp4`), after its title alone; files saved earlier keep their names. A show has the heart too, on its rows in Watch and in Track (not in Seen): while it is on, the next episode to watch is kept on disk, one and no more; with `behind=` set, the files of the older watched ones go to the Trash. Taking the heart off a show, or stop tracking it, moves all its saved files to the Trash. The switch *A–Z | Last watched* above Seen (A–Z at the start, kept until restart) orders the list: *Last watched* puts first what you watched or replayed most recently; titles with no such time follow alphabetically. The list of favourites (♥) keeps its own order and has no such switch. A favourite film is kept on disk whether it is watched or not, and in Seen too (one with no file is downloaded at the next check). It is kept one download at a time, into `path=<folder>` (default `~/videos`) as `<Title>/<Title> - S01E05 - <Name>.mp4` (the title is TMDb's, and the site's own name for it is cut from the episode's name). Downloads resume where they stopped after an interruption or a restart, and a failed one is retried at the next check; until the file is there a click plays the title from its site (except while a browser window of its download is up, when a click does nothing). **How large a video is downloaded** follows the screen: of the versions a stream offers, the best one that fits the monitor (measured as a player shows it, scaled to fit, with 15 % to spare, so 1440x720 fits 1366x768 and 1920x1080 does not) is taken; when the only version is larger than the screen it is taken anyway, and when several are larger the smallest. This holds for HLS streams and, through yt-dlp's `-S res:`, for YouTube and the other sites yt-dlp reads (podcasts). The monitor's own size is used (and re-read when monitors change); `screen=<width>x<height>` in `[movies]` says another one, for a TV for instance, and `ytdlp=-S res:480` overrides it for yt-dlp.
- **Films and episodes that need a browser window:** for a film or an episode that only a player the app cannot read has (for `fsonline_one`: `mfw09.org`, and any server whose page is a "Byse Frontend" app, when no other server gives a stream; the episodes after it that need a window too are left out of mpv's list, so each is a click), the app opens a Chromium window on that player when the film's download comes up, and the row says `opening browser`, then `press play`. Press play and do whatever the page asks of a person: the window sees which stream the player asks for and closes at once, and the app downloads that stream with ffmpeg like any other (as `.ts`, like the plugin's other streams, with subtitles if the player names them). The app never solves, replays or skips the site's check, and does not hide that a program opens the window; if the site turns the window away, the film cannot be fetched this way. The window keeps its profile in `~/.cache/flux-tray/browser`, so the site may remember the device from one film to the next (delete the folder to forget it). You have 5 minutes from the moment the page is open. If you close the window, or nothing plays in time, or the page will not open, the row says so in one sentence and the next check does not open the window again; a click on the row plays the film from its site, in a window of its own. *Stop tracking*, or a cancel, closes the window. The download queue does one thing at a time, so while the window waits the other downloads wait behind it. It needs Playwright and a Chromium (see Requirements).
- **Subtitles:** the subtitle files a provider gives (`.srt`, `.vtt`, `.ass`) are saved next to the video with their language, `<name>.ro.vtt`, and mpv loads them on its own; the English subtitles of a YouTube video are saved for a podcast; an episode with none of its own gets YouTube's auto-generated captions instead, from a second yt-dlp run that cannot fail the episode (`ytdlp=--sub-langs en,ro` adds languages to the English one, and a language the video has no caption in is YouTube's machine translation; `FLUX_TRAY_DEBUG=1` says why a caption was not saved). From fsonline.one it is one subtitle: the Romanian one if the site has it, otherwise the English one (never both). RSS feeds carry none.
- **No subtitles yet:** a film, or the newest episodes of a show, that `fsonline_one` or `sitefilme_com` has no subtitles for is not listed in Watch; its row in Track says `no subs yet` and the site is asked again after some hours. A title whose original language is Romanian needs none. A provider of your own says so with `'no_subs': True` on an episode of `list_episodes`.
- **The popup:** it gives its height back when an open list is collapsed, and if the last news item was read while Movies was open, collapsing Movies closes it. The Movies and Podcasts accordions are at the bottom, closed until their header is clicked (the headers of Movies, Podcasts and Music are one row of tabs, Movies on the left, each as wide as the others, and the open one is underlined like the open tab of Movies; a header that is not shown leaves its width to the others) (the *Podcasts* one lists the podcasts of `[podcasts]` that have an episode to watch, and is not there at all while none has, except that it is shown with a notice at its top while lines are left in `[movies]`; open, it is as tall as the open Movies and Music, half the screen, however few podcasts there are, and a longer list scrolls). **Watch** lists the tracked titles with something to watch or something downloading, the one tracked last first. A row reads `Title - S01E05/73 Name - ready - 2 new` (the number after the slash is how many episodes TMDb gave; a film is its name only). The marker is green when the next episode can be played now (its stats say `ready` for a file and nothing when it plays from the site), amber while it is queued or downloading (with the percent) or looked for, red when it failed (the reason is in the tooltip) and blue while it plays. **Click** the row to play the next unwatched episode in the shared mpv window. **Right-click** opens a menu beside the row, the popup staying open: *Mark as not watched* and *Stop tracking*. A new podcast episode only plays the notification sound; a new episode of a series or a film makes no sound and does not open the popup (its row is updated, and it is there when you open the popup). Neither accordion counts in the tray badge, and what is in them does not keep the popup open: when the last news item is read, dismissed or marked read, the popup closes even with podcasts, series or films waiting (a popup you open by hand shows them). The one exception is the Movies accordion while it is open: the popup then stays, with "No unread items" in the list, until you right-click an empty part of it, press Escape or click the tray icon (an open Podcasts accordion does not hold it). The Music, Podcasts and Movies accordions work as one: only one is open at a time, and opening one closes the one that was open. Downloads update the rows in place.
- **Watched:** an episode counts as watched when playback reached 90 % of it, or got to its last 20 seconds after at least half, and at least half of it was actually played (seeking over it to find your place does not count; carrying on from where you stopped counts what came before); mpv not answering for a few seconds (a laptop waking from sleep) does not end the tracking. When mpv goes on to the next entry of its list, that episode is tracked in the same way, whether it is a file or a stream. An episode that ends does not roll into the next one: mpv stays on its last frame and is quit there, as for a file played on its own. The state (what is watched, downloaded, where each unfinished episode stopped) is in `media.db`.
- **Carrying on:** an episode that is not finished starts again from a few seconds before where it stopped, also when a stream (or another file) took over the mpv window in between: files and streams share one window, the way one stream replaces another, and a stream that was in it is stopped.
- **Skipping a podcast episode:** *Skip this episode* in the right-click menu of a podcast's row drops the episode the row shows without playing it: it does not come back, it is no longer counted as new, and the row goes on to the next one (a download of it that waits is dropped and one that runs is stopped; a file already downloaded stays; the item is greyed while mpv is on that podcast). *Bring back the last skipped* in the same menu undoes it. Pressing next in mpv's own window does not skip: the episode keeps its place and comes back at the next click.
- **Taking an episode back:** *Mark as not watched* in the right-click menu puts the last watched episode back. Use it when an episode was played to its end while you were asleep. A film that was watched through has no row in Watch any more: click its row in Seen (a favourite film's row plays it again, so take its heart off first, which also moves its file to the Trash).
- **Keeping some watched files** (`behind=<n>` in `[movies]`, unset by default): only the `n` most recently watched episodes of a title keep their files; when another is watched, the files of older watched ones (video and subtitles) go to the desktop Trash, and the episodes stay marked watched, so they are not downloaded again. `behind=0` keeps none. Nothing is ever deleted without the setting, and nothing outside the media folder is touched.
- **Films:** a film that is watched through goes to Seen at once. A favourite film keeps its file, its page and its episode, and a click on its row in Seen plays it again, from the file if it is there, else from its site, from the start (the row says `Looking…` meanwhile and one sentence if it fails). Any other film is forgotten but for the mark; a file it has on disk from an earlier version is left where it is.
- **Sleep timer** (`sleep=<minutes>` in `[movies]`, off by default, minimum 5): after that long without any key or mouse input while an episode or film plays, mpv is paused with the question *Still watching? Press any key to carry on*, and carries on at the next input, so a film that nobody watches does not run to its end and get counted. It needs the X11 screensaver library (`libXScrnSaver`, `sudo xbps-install libXScrnSaver`) and does nothing without it. Choose a time shorter than a stretch you would watch without touching anything, or it will interrupt you.

### Music

- **Playlists** (`[music]` in `config.conf`, one per line: `source|display name|options`): a YouTube or YouTube Music playlist, a SoundCloud set, a Bandcamp or Mixcloud page (anything yt-dlp reads), a radio (an `.m3u` or `.pls` address, or `stream:<url>` for a plain Icecast address), or a folder or `.m3u` or `.pls` file on this computer (`~/Music/albums`). The options are the words `shuffle` and `loop`. Spotify, Apple Music and Tidal cannot be played (DRM). A playlist's songs are read at the start (a line added later is read the next time the popup is built) and again when you open it and the last reading is more than a day old.
- **The popup:** a **Music** accordion, its header the last of the row of Movies, Podcasts and Music, closed until its header is clicked, there while `[music]` has a line or a song is saved (its header counts nothing and it never keeps the popup open). Open, it is as tall as the open Movies accordion (half the screen) however few playlists there are; a longer list scrolls. A playlist's row reads `Name - 12 songs`; clicking it opens its songs, **▶** plays it, and **■** (the same button while it plays) stops it. Clicking a song plays the playlist from that song, and clicking the song that plays pauses it and goes on. A radio has no songs to show: clicking it plays it. The row that plays and the song that plays have a blue marker. A song is shown, played and saved under a cleaned name: the `(Official Music Video)` or `[Official 4K Video]` at the end of a video's title goes (`(feat. X)` and `(Live)` stay), and a channel that is not the singer (a label, a VEVO channel) is not put in front of a title that names the singer (`Metallica - Nothing Else Matters`, not `Warner Records Vault - Metallica - Nothing Else Matters`), so the file is `Singer - Title.webm`; `tools/rename_saved.py` renames the files saved before (below). The popup closes when music starts. A playlist that cannot be read says so on its row (the reason is in the tooltip), and a click reads it again.
- **Playing:** music plays in a second mpv of its own (no window), never the shared video window. A film or a live stream that starts there pauses the music, which does not go on by itself; the music mpv ends after being idle for five minutes.
- **Saving:** the **♥** on a song downloads its best audio as the site has it (no re-encoding, its tags written when `ffmpeg` is installed, the artist and title as the popup shows them) into `path=` of `[music]` (default `~/Music/`) as `<Playlist>/<Artist> - <Title>.<ext>`, one at a time, and puts it in **Saved**, the first row of the accordion, which is also written as `Saved.m3u` in that folder so any player can open it. The heart shows `♥…` while a song waits, the percent while it downloads and `♥!` when it failed (click it to try again). A song is saved once, whichever playlist it is in, and a saved song plays from its file. Clicking the heart of a saved song takes it off the list and sends its file to the Trash. A song that did not finish downloading is downloaded again at the next start. A folder, a file and a radio have no heart. Songs saved before the names were cleaned (or before a name was given after the playlist's address in `[music]`) are renamed, and moved to the folder of that name, by `tools/rename_saved.py` in the clone: run it without arguments to see what it would do, quit Flux Tray, then run it with `--apply`.
- **Offline:** with no connection the playlists that need one are greyed and their songs hidden; **Saved** and the folders and files on this computer still play, and Saved plays shuffled.

### Providers

A provider is a Python file that teaches the Media section a site: where a tracked title is on it, which episodes it lists and where their files are. The built-in one is in `addons/providers/` of the checkout (so `git pull` updates it, and nothing is copied); a provider of your own goes there too. Nothing in `~/.config/flux-tray` is read as a provider. Providers are loaded at the next check after you save them, with no restart. A file whose name starts with `_` or `.` is not loaded, which is how one is parked (and brought back by renaming it). A provider that does not load is named on the row of a title that needed it. A provider runs inside the app with your permissions, like the scripts in `[launcher]`, so only keep files there that you wrote or read.

Built-in providers (in `addons/providers/`):
- `fsonline_one.py`: fsonline.one series and films
- `sitefilme_com.py`: sitefilme.com films (every film it lists is an HD copy; no series). It is asked after fsonline.one: for a film fsonline.one has no page for, and for one it has a page for but lists no HD copy of (`no HD copy yet` in Track), which then follows on sitefilme.com when that has it. A film already on a page stays there. Park it by renaming it to `_sitefilme_com.py`

The app names no site: it asks each provider, in the order of its `FIND_PRIORITY`, whether it has a tracked title, and reads the episodes of the page the first one gave; a film whose page lists no episode (a site without an HD copy of it) is asked for on the providers after that one, and the first that lists one takes it. (Earlier versions also took `[media]` lines, `matches`, `ORDER`, `fetch_discovery` and charts; they are not part of the contract any more.)

```python
# addons/providers/retrotv.py   (_exists and _get_json are yours: a request with a timeout)

NAME = 'retrotv'            # optional: the name episodes are listed under (default: the file name)
FIND_PRIORITY = 50          # optional: providers are asked lowest first (100 if none)
FIND_KINDS = ('series',)    # optional: ('movie',), ('series',) or both (the default)

def find(title, year=None, imdb_id=None, kind='series', tmdb_id=None):   # which title is on the site
    page = 'https://retrotv.example/show/' + title.lower().replace(' ', '-')
    return page if _exists(page) else None        # the address of the title's page, or None

def list_episodes(page):            # required: (title, episodes), oldest first
    show = _get_json(page.replace('/show/', '/api/show/'))
    return show['name'], [
        {'id': e['slug'], 'title': e['title'], 'date': e['aired'],
         'url': e['video'],                                    # the file to download
         'subs': [{'url': s['file'], 'lang': s['lang']} for s in e.get('subtitles', [])]}
        for e in show['episodes']]
```

That is a complete provider: the app downloads each `url` (resuming, with the subtitles) and does everything else. **`find(title, year, imdb_id, kind[, tmdb_id])`** (`year` and `imdb_id` may be `None`, `kind` is `'movie'` or `'series'`, the TMDb id is given if `find` takes `tmdb_id` or `**kwargs`) returns the address of the title's page on the site, which the same provider reads with `list_episodes`, or `None`. It is called from a thread and may take a while. It returns `None` when the site has no such title and raises when it cannot tell (the site is down or turns the request away): the app logs the error with the plugin's name, once until the plugin answers again, and tries the next provider. A provider can check the page's IMDb or TMDb id against the ones given, which is how `fsonline_one` takes the right page. An **episode** is a dict with

- `id`: any string or number, unique for the title and stable between checks (it is what \"watched\" is remembered by);
- `title` (it may be empty for an episode with `season` and `episode`: the number is shown alone), and `date` as `YYYY-MM-DD` (anything else is ignored). Titles with `S01E05` or `1x05` give the season and episode where the provider gives none, so list the episodes **oldest first**;
- `url` (and `ext`, `.mp4` by default or taken from the url) for a file to download, and `subs`, a list of `{'url': ..., 'lang': 'en', 'ext': '.srt'}` (`lang` and `ext` optional). Either may carry `headers`, a dict such as `{'Referer': 'https://...'}`, for a site that wants them;
- `season` and `episode` as whole numbers when you know them: they give the `S01E05` in the row and in the file name, and what `Start from` skips. Without them the numbers are read from the title;
- anything else you like (a `ref`, a page address), which is kept and handed back to you. The `url` is a file, not the page it was found on: keep the page in `ref`.

Two more functions are optional. Give episodes no `url` and define **`resolve(episode)`** to look the file up only when it is about to be downloaded (so that a check does not make a request per episode); it returns `{'video': {'url': ..., 'ext': '.mp4', 'headers': {...}}, 'subs': [...]}` (`headers` optional). A video whose url is an **HLS playlist** (`.m3u8`, a master or a media playlist) needs nothing more: it is downloaded with ffmpeg, which copies the version that suits the screen (see Downloads above) without re-encoding into an `.mkv` (or `.ts` or `.mp4` if `ext` says so). Progress is real, since the length is read from the playlist; a live stream is refused; the file appears under its final name only when complete; and a subtitle that fails to download is skipped instead of failing the episode. Or define **`download(episode, base, progress, cancelled)`** to fetch the files yourself (a command-line downloader, a site that needs a session): save the video as `base` plus its extension and each subtitle as `base.<lang>.<ext>`, call `progress(done_bytes, total_bytes_or_None)` now and then, stop when `cancelled()` is true, and return `{'video': path, 'subs': [paths]}`.

A site whose player only a person can get through (a page that runs a check of its own before it plays) can ask for a browser window instead of a file: **`resolve(episode)`** returns `{'browser': {'page': ..., 'referer': ..., 'match': ..., 'ext': ...}, 'subs': [...]}` in place of `'video'`. `page` is the address of the player (http or https, required), `referer` the page it is to be opened from (optional), `match` a regular expression for the address of the stream that the player asks for (optional, `\.m3u8` by default) and `ext` the extension the video is saved with, as for a video (optional, one that does not start with a dot is dropped); `subs` are as above. The app is meant to open the page in a browser window where you press play and do whatever the page asks of a person, take the address of the stream that the window itself asks for, close it and download that with ffmpeg like any other HLS video; it never solves, replays or skips the site's check. A video and a browser answer together mean the video: what a provider already has needs no window. A `page` that is not an http(s) address, or a `match` that is not a regular expression, is an error on the title's row, and a `referer` that is not an address is dropped. While the window waits, the title's row in Watch says `press play`. A window that is closed, a page that will not open or nothing played within 5 minutes fails the download with one sentence on the row; the next check does not open the window again, only a click on the row does.

**Helpers** you can import from `flux_tray.mediafiles`: `download_file(url, dest, progress=None, cancelled=None)` (resumable), `season_episode(title)` and `USER_AGENT`. Do your own requests with a timeout: a provider that hangs stops the checks of every title until it returns. Whatever a provider raises is shown on the row of its title, so `raise ValueError('the site changed its layout')` is a fine way to say what went wrong.

To try a provider without waiting for a check, run this in a terminal with the address of a title's page on its site:

```
cd ~/projects/flux-tray && python3 -c "
import sys
from flux_tray.constants import PROVIDER_DIR
from flux_tray.providers import Providers
providers = Providers(PROVIDER_DIR); providers.refresh(); print('not loaded:', providers.errors or 'none')
provider = providers.by_name(sys.argv[1]); title, episodes = provider.list_episodes(sys.argv[2])
print(provider.name, '-', title, '-', len(episodes), 'episodes'); [print(e) for e in episodes[:3]]" retrotv 'https://retrotv.example/show/the-show'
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
  - **Detection:** nothing checks on a timer or when the popup opens. A check is made when a request of the app fails (news, weather, live channels, podcasts, films and series, music, posters, the package scan and installs; at most one every 5 s), and when there is no network at start. It checks that a public address accepts a connection **and** that a hostname resolves, so a DNS-only outage (the link looks fine, but nothing with a name works) counts too. A failed check is made again after 3 s, and it takes two in a row to go offline, so one dropped check doesn't flash the banner. While offline it checks every 10 s until the network is back. So the banner shows when something next fails: with the default news interval, up to 10 minutes after the connection drops, or at once when you press Refresh. A song or radio that the music player itself cannot load is not a request of the app and starts no check.
  - **Cause:** hover the banner for what failed and since when: DNS lookups failing, the router answering but the internet being unreachable (provider or upstream), the router not answering, or no default route (the link is down). The same line goes to the debug log (`FLUX_TRAY_DEBUG=1`).
  - **Reset network button:** if `reset=<command>` is set in `[network]` (for example `reset=~/.local/bin/reset-network.sh`), the banner gets a "Reset network" button that runs it. It only runs when you click it; the button is disabled for 20 s while the connection comes back.
  - **While it shows:** left-clicking news items, saved items, feed headers, live channels and the "Updates available" header does nothing (and so do the menu's open buttons); right-clicking a news item still dismisses it (as does "Mark all read"). On the first successful check the banner goes away and feeds, weather and live channels refresh immediately instead of waiting out their intervals.

## Requirements

- Python 3.14 or newer (older versions are refused at start), PyGObject (GTK3), pycairo, `feedparser`
- `xbps-install` / `xbps-query` for update detection (Void Linux only)
- `topgrade` (optional, `sudo xbps-install topgrade`) to install updates with it; see [Passwordless updates](#passwordless-updates-optional)
- `streamlink` and `mpv` (0.42 is the version it is written and run on) for Twitch and YouTube Live streams; `mpv` also plays the podcasts, series, movies and music
- `libXScrnSaver` (optional) for the sleep timer of the Media section
- `requests` and `beautifulsoup4` for the built-in providers `fsonline_one` and `sitefilme_com` (`sudo xbps-install python3-requests python3-beautifulsoup4`); `imdb_charts` and `tmdb_charts` need neither
- `yt-dlp` for YouTube and other sites in the Media section, and for the playlists and saved songs of Music (`sudo xbps-install yt-dlp`), and `ffmpeg` so that it can join the best video and audio streams (without it yt-dlp takes the best single file), write the tags of a saved song (without it the song is saved without tags), and for HLS (`.m3u8`) streams from plugins
- `playwright` (the Python package) and a Chromium, only for a film that a player lets through to a person in a browser window and no one else (see *Films that need a browser window* below). To leave the system's Python alone, the app is started from a virtual environment that still sees the system packages (PyGObject and the rest):

  ```bash
  python3 -m venv --system-site-packages ~/.local/share/flux-tray/venv
  ~/.local/share/flux-tray/venv/bin/python -m pip install playwright
  ~/.local/share/flux-tray/venv/bin/python -m playwright install chromium   # or: sudo xbps-install chromium (the app uses it when Playwright's own is not there)
  ~/.local/share/flux-tray/venv/bin/python ~/.local/bin/flux-tray            # and the same in the autostart entry's Exec=
  ```

  Without them everything else works, and such a film fails with a sentence on its row that says what to install.
- `trafilatura` (a Python package, optional) for the whole article in the news window: see **News window** above
- `webp-pixbuf-loader` (optional) for the news window's WebP pictures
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
| `flux-tray.log` | what went wrong, one line each with the date and time (a failed request, a plugin that did not load, a database or config problem, mpv or streamlink not starting, going offline and coming back, an episode that could not be played from its site with what each server said, and any error nothing caught, with its traceback); routine messages are not in it. The same message is written at most once an hour, the part of an address after its `?` and any token are hidden, and at 256 KB the file is renamed `flux-tray.log.1` (replacing the last one) and a new one starts. `FLUX_TRAY_DEBUG=1 flux-tray` still prints everything, notes included, to the terminal |
| `state.json` | read/unread state, the Read later list, timestamps, cached updates and live channels, the end of a running countdown (safe to delete to reset, which also forgets saved items) |
| `media.db` | what the Media, Podcasts and Music sections keep: the library's titles and what you did with them (tracked, seen), the episodes, what is watched and downloaded and where each stopped, the podcasts' and the music's too (a SQLite file; safe to delete to start the library again, the downloaded files stay) |
| `config.conf.v1`, `media.json.v1`, `media_cache.json.v1`, `metadata_cache.json.v1` | only if an earlier version left them: copies it set aside, which nothing reads (delete them when you like) |
| `state.json.corrupt` | only if `state.json` could not be read as JSON when the app started: the app moves it here, starts with an empty one and never writes over this copy (a later corrupt file replaces it). Repair it by hand and rename it back, or delete it |
| `notification.wav` | sound played on new items and when the timer ends (no sound if the file is absent); the single sound of new items (podcasts too) is skipped while an mpv window is fullscreen, the double sound of a live update is not |

For a bug report: `flux-tray --report` prints the commit the app runs from, the memory each running tray uses, the number of rows in each table of `media.db` and the last 50 lines of the log with every address cut to its site (read them before you share them: titles stay). `flux-tray --version` prints the commit alone. Neither starts the app or writes anything.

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

[movies]
# Series and films: Find, Track, Seen and Watch read TMDb (they need tmdb_key); the app looks
# for the titles you track on the sites of the providers (addons/providers of the checkout),
# plays them in mpv from their site. A favourite (the heart) is downloaded and plays from its file: a film, or the next episode of a show.
# Podcasts are in [podcasts], below.
# path=<folder> downloads go to (default ~/videos)
# interval=<minutes> between checks (default 60, minimum 10)
# ahead=<n> unwatched episodes kept downloaded
# per podcast in mode=save (default 2)
# behind=<n> watched episodes whose files are kept per title; older ones go to the Trash (default: all are kept)
# sleep=<minutes> without a key or mouse input after which playback is paused (default: off; minimum 5)
# screen=<width>x<height> the video size to download: the best that fits it, or the
# smallest there is when none does (default: the monitor's own size)
# ytdlp=<arguments> added to every yt-dlp run, e.g. -S res:720 --cookies-from-browser firefox
# tmdb_key=<API Read Access Token> (themoviedb.org): the token Find and Track read TMDb with
# omdb_key=<key> (omdbapi.com): the IMDb rating of every title Find lists, asked once a day (and of a hovered one);
# Find's trending lists a title in neither Romanian nor English only with 8.0 or more from 10,000 votes (none without a key)
# omdb_daily_limit=<n> requests to OMDb a day (default 1000, the free key's); Find says when it is reached
# queue=<id of your TMDb list>: the list you edit on themoviedb.org. A title on it
# is tracked; a comment on it can say seen, or from S02E05 (where a show is to be started)
path=~/videos

[catalogs]
# What the Find tab lists, one per line, source|display name (optional)|order (optional).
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
#   options: keep=<n> unwatched episodes kept downloaded for this podcast in mode=save, and put
#        in mpv's list after the one you click in mode=stream (default: ahead= of [movies]; 0 downloads
#        only when you click, or plays just the one you click). Files go to path= of [movies].
# mode=stream|save stream plays an episode from its address and downloads nothing (the default);
# save downloads the next unwatched episodes and plays the files (a YouTube or yt-dlp: podcast is
# played from the page of each episode through mpv's yt-dlp, with ytdlp= of [movies] as far as
# mpv can be given it)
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
- Destroying the popup does not destroy the rows of the accordions (Watch, Find, Track, Podcasts): the lists hold the rows, the accordion holds the lists and the buttons' handlers hold the accordion. `show_popup` therefore calls `dispose()` on each accordion before it destroys the window; a new list of rows that an object of its own owns needs the same. Without it every rebuild kept its rows, about 8 MB with 250 Find titles.
- Package updates are system-wide rather than feed-based, because GitHub's atom feed is a sliding window and version bumps get missed.
- Threading: `lock` guards state, `_check_lock` RSS cycles, `_xbps_lock` xbps scans and installs, `_twitch_lock`/`_youtube_lock` their respective live-channel checks. All GTK mutations from threads go through `GLib.idle_add`.
- A failed xbps scan or Twitch request keeps the previous state; failed scans back off exponentially up to the normal update interval.
- The install timeout kills the whole process group (`sudo` and the `xbps-install` it forked).

## Known limitations

- `Gtk.StatusIcon` is deprecated upstream but still works on XFCE and most X11 panels; the app silences its deprecation warnings. If a future GTK drops it, the tray icon will need porting to an AppIndicator (which would replace the popup with a menu).
- Twitch's GQL API is unofficial and undocumented; it can break without notice.
- YouTube Live detection depends on streamlink's own YouTube plugin staying current with YouTube's changes; a channel's liveness check takes a few seconds (full streamlink extraction), unlike Twitch's near-instant batched check.
- Update detection and installs are Void-specific.
- Music has no next, previous, volume or media keys of its own: click another song to jump, click the playing song to pause, use the sound mixer for the volume.

## Project layout

```
flux-tray              launcher (symlink it into ~/.local/bin)
flux_tray/
  app.py               FluxTray (assembled from the mixins below), signals, main()
  constants.py         constants shared by several modules
  config.py            config.conf: creation, every section reader, the single writer
  state.py             state.json load/save
  log.py               the log file (what went wrong) and the debug notes on stderr; hooks for uncaught errors
  report.py            --version and --report, printed without GTK
  rules.py             item ids and ages, mute rules, highlight words, category and author lines
  article.py           the news window's text and picture from a feed, the page download, the article read out of it (no GTK)
  windows.py           day/time windows for per-channel live schedules
  schedule.py          recurring timer actions: parsing, saving, occurrence maths
  network.py           connectivity probes and diagnosis
  updates.py           the xbps dry run and its parser
  pkgnews.py           what the news window adds for a void-packages commit: changelog since your version, or homepage (no GTK)
  live.py              Twitch/YouTube live checks and formatting
  playback.py          one persistent mpv fed by streamlink
  music.py             [music]: reading playlists, what media.db keeps of them, saved songs (no GTK)
  tmdb.py              TMDb: trending, lists, a title's details, the genre names (no GTK)
  omdb.py              OMDb: the IMDb rating and the rest by IMDb id, the daily limit kept in the db (no GTK)
  library.py           the library: titles, catalogs, marks, the queue list's words and events, following a title, what media.db keeps (no GTK)
  providers.py         the site providers: loading the plugins, finding a title on a site, what a provider returns checked (no GTK)
  watching.py          what the Watch tab lists and says of a title (no GTK)
  streamwindow.py      the stream playlist: which address is which episode, and what mpv's list needs to hold the season (no GTK, no mpv)
  mediafiles.py        episode titles and numbers, file names, partial files, downloading one episode (no GTK)
  posters.py           the hover's poster cache (no GTK)
  dlqueue.py           the download queue the podcasts, the music and the library each run (no GTK)
  browsercatch.py      the browser window in which you press play, and the stream address it asks for (Playwright; no GTK)
  db.py                media.db: the connection and the migrations (no GTK)
  audio.py             the second mpv that plays music, with its own socket (no GTK)
  weather.py           Open-Meteo, MeteoAlarm, weather glyphs
  desktop.py           sound, fullscreen detection, editor, launcher
  links.py             opens feed links only when they are http(s) addresses
  hotkey.py            the keys taken from other windows, Right Shift + / and a self-opened popup's ↓ (no GTK)
  fileutil.py          write_atomic: a file replaced whole, through a temp file of its own
  gi_env.py            the GObject-introspection imports, in one place
  ui/                  mixins: feeds, live, library (the Movies accordion, the check, the hover), following (tracked titles: the pass, downloads, playing), podcasts, music, weather, updates, timer, icon, connectivity, popup, keys (the popup driven from the keyboard), reader (the window beside the popup for news); rows (what the media lists share)
tests/                 one test file per module, plus facade.py, helpers.py and run_stubbed.py
tests/golden/          the popup's widget tree for each scenario, and the script that makes it
docs/                  FEATURES.md (what each test pins), ARCHITECTURE.md, DESIGN.md, STATUS.md (what is verified), BACKLOG.md (what is open),
                       HISTORY.md (older per-change evidence), WORKFLOW.md (running things in a session), GOTCHAS.md, XFCE-VALIDATION.md
addons/providers/      the site providers (fsonline_one, sitefilme_com)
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
