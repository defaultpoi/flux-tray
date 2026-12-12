# Checks on a real desktop

The tests run without a panel, a tray host, a player window or a network that
answers like the real ones. Everything below needs the real thing: Void Linux,
XFCE on X11. [FEATURES.md](FEATURES.md) says which features each section covers.
Tick an item only after doing it, and write down what was not done in
the Evidence section below; a green CI run does not tick anything here.

## 1. Environment and launch

- [ ] `echo "$XDG_SESSION_TYPE"` prints `x11`.
- [ ] `python3 -c 'import gi; gi.require_version("Gtk", "3.0"); from gi.repository import Gtk'` works, and `feedparser` imports.
- [ ] The panel's notification area (or a status notifier host) is running.
- [ ] `FLUX_TRAY_DEBUG=1 flux-tray` in a terminal starts without a traceback.
- [ ] `./install.sh --autostart` makes `~/.local/bin/flux-tray` and `~/.config/autostart/flux-tray.desktop`; after logging out and in the tray is there without a terminal.
- [ ] `./install.sh --no-autostart` removes the entry only; `./uninstall.sh` removes the link and the entry and leaves `~/.config/flux-tray`.

## 2. Tray icon and popup

- [ ] The icon in each state: nothing unread (with the temperature), unread news (a green disc with the count), updates available (a red disc with the count), severe weather alert (the temperature in the severity colour, no disc; with unread items the disc with the count in the severity colour instead; nothing blinks); the badge counts news, updates and alerts and nothing else.
- [ ] Left click and right click open the popup; click elsewhere and switching windows leave it open; Escape, a click on the tray icon and a right-click on an empty part of it close it; it does not steal focus from the active window. With the Movies accordion open and every news item read it stays open.
- [ ] Compare the popup with `tests/golden/popup_full.json`'s rows: Live now, Movies, feeds, Read later, Updates available, orphans, then the timer area and the buttons Launch, Timer, Edit config, Refresh, Mark all read, Quit.
- [ ] A long feed list, long titles, non-ASCII text, a narrow panel; the popup width with and without the weather bar.
- [ ] Left click on a row opens it in the browser and marks it read; right click marks it read only; the bookmark icon saves it; a feed header click marks the feed read; the feed menu (open, open all as tabs, mute, send to Read later).
- [ ] A feed whose item link is `file:///etc/hostname` or `ssh://x`: clicking the item marks it read and opens nothing.
- [ ] A breaking item pulses until it is read; an item sent to Read later makes no sound and no badge.
- [ ] Movies accordion (its header reads `Movies (6 - 20)`, the rows of Watch then those of Find), Watch tab, with a series tracked and one of its episodes downloaded: the row shows the next episode and what is done about it; a left click plays it in mpv (the episodes after it follow as a playlist) and a right click opens the menu beside the row with the popup staying open: *Mark as not watched*, *Stop tracking*, and for a film *Remove movie and its file* once it is watched (the file goes to the XFCE Trash and the row goes without the popup closing or the other rows moving).
- [ ] Podcasts: with a podcast of `[podcasts]` that has a new episode, a **Podcasts** header sits above **Movies** and opens a list of its rows (click plays, right-click opens the menu, hover shows its tooltip, there is no hover preview with a poster); with none it is not there. With a podcast line still in `[media]`, the header is there with a notice at the top of its list that names the line and says to move it to `[podcasts]`. A new podcast episode plays the sound and does not open the popup; a new episode of a series or a film does. Read the last news item with a podcast and a series waiting: the popup closes, and opens again by hand with both accordions.
- [ ] Music: with a line in `[music]` (a folder is enough), a **Music** header sits above **Podcasts** and opens its playlists (name and number of songs); clicking a row opens its songs, **▶** plays it and the popup closes, music comes out of the speakers, and opening the popup again shows a blue marker on the playlist and the song and a **■** in place of the **▶**; **■** stops it; clicking a song plays from it and clicking the playing song pauses and resumes it. With no `[music]` line and nothing saved the header is not there. An empty news list leaves the Music list short (about two rows) and scrolling: note what you see.
- [x] (2026-12-10) The Music, Podcasts and Media accordions are one: with each open in turn, clicking another header closes the open one and opens the other, and clicking the open one closes it. An open Music list is as tall as the open Media accordion (half the screen), also with one playlist and an empty news list. The owner answered ✓ to the clicks of the commit: an open Music list as tall as Media's, Media opened over an open Music, Media closed again; whether Podcasts joined in, and a Music list with an empty news list, were not reported.
- [ ] Track tab, a series: *Start from…* opens a popover beside the button and the popup stays open under it; the season and episode boxes take clicks on their arrows and typed numbers (the popup is not a normal window: check that typing works), *Start here* closes it and the button then reads *From S0xE0y*, *From the beginning* is greyed until a start is set and takes it away; with a series that is already downloading, the episodes before the start stop and the start episode is the next one downloaded.
- [ ] Find tab, with a real `tmdb_key`: the catalog's titles (trending, unless `[catalogs]` says otherwise) show with a `MOVIE` (amber) or `SERIES` (blue) tag, the rating and the genres and no site name; a left click tracks a title (the row says *Tracked* and it is in Track), a right click makes it seen, a click on a Seen row tracks it again; hover a title: the preview opens to the left of the popup, shows the poster once it is cached and closes when the mouse leaves; leave a download running with the popup open for a minute and hover: the preview appears once, not repeatedly.
- [ ] Launch opens the configured entries; Edit config opens the file in the editor.
- [ ] Weather: today and forecast, the arrow button, the popup refits when data arrives; an alert changes the icon.
- [x] (2026-11-29) With the MeteoAlarm feed listing an alert for a coming day: the `›` button on the first slide takes the severity colour with a white arrow, and on the forecast slide that day shows a solid warning triangle in the colour with a white exclamation mark, level with the digits, in place of its umbrella (a day with rain too), and hovering it shows that day's alert text, as the tray icon does.
- [x] (2026-11-29) With an alert in force now: on the first slide the temperature reads with one decimal (`9.4°C`) and the values the alert touches keep its colour without pulsing.
- [x] (2026-11-29) With the MeteoAlarm feed listing an alert for a coming day: the `›` button's tooltip names the day and the hazard (an alert for the next three days showed correctly), and the forecast slide shows the warning triangles for it.
- [x] (2026-11-29) An alert that spans midnight lands on the right days: MeteoAlarm's warning issued 2026-11-29 10:04 (GMT+2) and lasting until 2026-12-02 23:59 (GMT+2) is represented correctly in the app on each day.
- [ ] Note how many days ahead your country's feed really goes (the alert above ends three days ahead; that is its end, not the feed's limit).
- [ ] Lines the old media code left behind: with `engine=new` (or `discovery=`) still in `[media]`, the first row of Find says that it is not read any more and to delete the line; with source lines still in `[media]` the Podcasts accordion says they are not read any more and where podcasts go. Delete the lines: the notices go at the next popup.
- [x] (2026-11-28) With `https://g1line.ro/api/news.php|G1line` in `[feeds]` (the real site): a **G1line** section appears with up to 30 rows reading `source: title` (the region in the hover's Categories line); hovering a row whose title is cut shows the whole title, then the summary; a left click opens the source's page in the browser and marks the row read. Quit and start again: the rows still read the same and the summaries are back after the first check. Note how many items the first read gave (30 if `per_page` is honoured, 12 if the API ignores it).

## 3. Background activity, network and the real tools

- [ ] Idle for 15 minutes with feeds, Twitch, YouTube, weather and media configured: `ps -o pid,pcpu,pmem,rss,etime,cmd -C python3` shows no climb in CPU or memory.
- [ ] Pull the network cable or turn Wi-Fi off: the offline banner and the diagnosis appear, nothing polls; turn it back on: everything catches up once, without a storm of checks.
- [ ] A Twitch and a YouTube channel that are live show their row; clicking plays in mpv at the configured quality, a second click reuses the window, the title reads `<Site> · <name> · <title>`.
- [ ] Without streamlink or mpv installed, a click opens the browser.
- [ ] A package update: the list, "Install all", the summary of changes afterwards, orphan removal.
- [ ] A series and a film tracked from the Find tab, with the fsonline.one provider and a real mpv: the site is found (the Track line says where it is followed), the next `ahead` episodes download with progress and subtitles, a click plays and the rest follow as a playlist, an episode counts as watched when it ends, the queue goes on while one is being watched; a film with no episode listed stays in Track until the site has it. *Start from…* on a series skips what is before it.
- [ ] A film that only mfw09.org has (Playwright installed as the README says; its fsonline.one title tracked, so that its download comes up): a browser window opens by itself on the player, the row in Watch says `opening browser`, then `press play`; press play and pass whatever the page asks: the window closes, the row shows a percent, the film is `ready` and plays in mpv with its subtitles. Then, with another such film: close the window instead, and the row says in one sentence that it was closed; no window opens at the next check (a click on the row opens one); leave a window alone for 5 minutes and the row says nothing played in time; *Stop tracking* while a window waits closes it. Without Playwright installed the row says what to install.
- [ ] A podcast of each kind in `[podcasts]` (a feed, a YouTube channel, a `yt-dlp:` line) with a real mpv: the first check leaves only the latest episode waiting; `keep=1` keeps one downloaded, under `~/videos/<Podcast>/`; a click plays it and the rest follow as a playlist; watched through, it is marked and the next is downloaded; stop part-way and click again: it carries on from the place. A second check of the same feed does not read it again (`FLUX_TRAY_DEBUG=1` shows the 304). Remove a finished podcast through its menu: its line leaves `[podcasts]` and the files stay.
- [ ] A playlist of each kind in `[music]` (a YouTube or YouTube Music playlist, a SoundCloud set, a radio `.m3u` address, a folder) with a real mpv and the real sound: each is read (its songs listed), plays, and the sound is the right one. The **♥** of a YouTube song downloads it to `~/Music/<Playlist>/Artist - Title.<ext>` (check it plays in another player and has its tags), **Saved** appears with it and `~/Music/Saved.m3u` lists it; the heart of a saved song sends the file to the Trash. Start a film or a Twitch stream while music plays: the music pauses and does not go on by itself. Unplug the network: the site's playlists grey out, **Saved** and the folder still play, and Saved plays shuffled. A Spotify address shows an error on its row, not a crash.
- [ ] A master playlist whose variant is `file:///etc/hostname` is refused with a message, not read.
- [ ] Start a movie, switch to a Twitch or YouTube stream from the Live section: the same mpv window is reused (no second window, no flicker of closing and reopening) and `pgrep -a streamlink` shows only the new stream's. Click the movie's row again: it carries on from a few seconds before where it was left, and the stream's streamlink is gone.
- [ ] With mpv 0.38 or newer (what Void ships), resuming works. If it does not, the log (`FLUX_TRAY_DEBUG=1`) says "mpv did not take start=" and the file plays from the beginning.
- [ ] Sleep timer: with `sleep=5`, leave a film playing untouched for 5 minutes: it pauses with "Still watching?" on screen, and a key or a mouse move carries it on. Let it play a further 5 minutes unattended: it pauses again. Without `libXScrnSaver` nothing happens and the log says so.
- [ ] Suspend and resume while an episode plays: tracking carries on after the wake (finish the episode: it counts as watched).
- [ ] Fall asleep through an episode that then plays to its end: it counts as watched (unavoidable); *Mark as not watched* puts it back. A film that was watched shows "removed in 23 h"; *I didn't finish it* stops that; after the grace period the file is in the XFCE Trash and the film is gone from Watch.
- [ ] `behind=1` with three watched episodes downloaded: the two older ones (and their subtitles) are in the Trash, the newest is still on disk, none is downloaded again.
- [ ] With an `omdb_key`: a minute after a check, Find's trending lists a title in a language other than Romanian or English only if IMDb rates it 8.0 or more from 10,000 votes or more, and none that is not rated yet (the hover of a listed one shows an IMDb rating of 8.0 or more and the votes), and the count in the Find tab matches the rows; `FLUX_TRAY_DEBUG=1` shows the requests, which stop at the day's limit. The titles of a `list:<id>` line stay as they are.
- [x] (2026-12-12) Watch tab hover, with a film and a series that a site has: hover a row: the preview opens to the left of the popup like Discover's, with the poster once it is cached, and closes when the mouse leaves (the row's own tooltip, *Click to play* and the like, shows too). A film shows *Budget* and *Box Office* as dollar amounts (a film TMDb has none for shows neither); a series shows neither; there is no *Rated* row (no TV-MA, PG or R) and no *DVD* row anywhere, on Discover too. A title hovered before this change shows its budget after the second hover or so (its details are asked again once).
- [ ] With a real `tmdb_key` (the API Read Access Token; no `tmdb=` line needed) and an `omdb_key` in `[media]`: hovering a title the first time gets its genres, poster, ratings and ids (`FLUX_TRAY_DEBUG=1` shows the lookups; no key appears in it). With a wrong `tmdb_key` a notice at the top of Find says so and nothing is cached as not found (fix the key: the next check looks again). Note which of TMDb's fields were empty.
- [x] (2026-11-29) With `discovery=` naming IMDb's charts and `tmdb-charts:trending-movie movie, tmdb-charts:trending-tv series` and a real `tmdb_key`: the TMDb titles showed in the Discover list (the charts were dropped in the media switch of 2026-12-08, so this is history, not a step).
- [x] (2026-12-12) Rows of the Find tab show the title, then the tag `MOVIE` (amber) or `SERIES` (blue), the stars and the genre, and no site or chart name; the rows of Track start their second line with the same tag and have no icon in front.
- [ ] Rows of the Seen tab show the same tag and no site or chart name, and the tab is in alphabetical order (a title starting with an accent, such as `Țara`, among the T's, not at the end).
- [x] (2026-12-12) The bar above Find's list, in the real popup: the switch *All | Movies | Series* lists only films or only series, with `n of N` on the right; *Filter* opens a popover under the popup (a click in it or outside it does not close the popup; Escape closes only the popover) with a minimum of stars and one genre, each applying at once, and *Clear*; the button reads `Drama · ⭐7+`; the choice survives closing and opening the popup.
- [ ] The bar above Find's list, the rest: a long genre name is cut short in the Filter button without widening the popup; the counts of the tab and of the header do not change while something is set; the choice survives a refresh of the lists and is gone after a restart; left-clicking a title in a filtered list tracks it and `n of N` follows; *Clear* leaves the sort.
- [x] (2026-12-12) The sort and the switch of Track, in the real popup: *Filter ▾*, *Sort*, *Stars ↓* lists the most stars first (a title that shows none last) and `by stars` shows on the right, *Chart order* brings the catalog's order back; the Track tab's switch *All | Movies | Series* lists only films or only series with `n of N` on the right, the tab's count does not change, and the sort and the switch survive closing and opening the popup.
- [ ] With two or more live channels, start one; **Right** and **Left** in the mpv window switch to the next and previous live channel (and not to the same one when it is the only live one). Then play a downloaded episode in the same window: Left and Right seek again. Note the mpv version.
- [ ] A stream whose title has emoji and non-Latin text (Japanese, Cyrillic): the window title keeps the text and drops the emoji.

## 4. Shutdown, restart and files

- [ ] Quit from the popup and `kill` (SIGTERM) both leave cleanly: no traceback, the icon goes, no mpv, streamlink, yt-dlp or ffmpeg left behind (`pgrep -a 'mpv|streamlink|yt-dlp|ffmpeg'`).
- [ ] Quit during a download: no `.part` file stays that cannot be resumed or removed; the next start is clean.
- [ ] Kill -9 and start again: `state.json` loads; a corrupt one is set aside as `*.corrupt`, not lost; `media.db` opens (a file that cannot be opened is said in the log and the app runs without it).
- [ ] Edit config.conf by hand while the app writes it (mark a feed muted in the menu): both changes are there afterwards, and no `config.conf.*.tmp` stays.
- [ ] The first start of the version with only the library, on your own config folder (copy it first): `media.json`, `media_cache.json` and `metadata_cache.json` are now `*.v1` (`ls ~/.config/flux-tray`), the log names them once, nothing of the old Track list, watched marks or dismissals is there (as the plan says) and the downloaded files are untouched; a second start renames nothing. Delete the `*.v1` files when you like: nothing reads them.
- [ ] Start and stop five times: no second tray icon, no leftover processes.

## 5. Timer, schedule and suspend

- [ ] A countdown survives a restart of the app and a reboot (the remaining time is right).
- [ ] Suspend past a countdown's end, resume: it is shown as missed, pulses, and acknowledging stops it.
- [ ] A scheduled action fires once for its local date, with the warning slide before it and Snooze.
- [ ] Leave it running for 24 hours with `FLUX_TRAY_DEBUG=1` going to a file: no repeated exceptions, no drift in the timer, no duplicate notifications.
- [ ] Restart the XFCE panel: the tray icon returns without restarting the app.

## Evidence

Date, Flux Tray commit, Void package versions, XFCE, GTK3, Python, the panel's tray host, results, and the log lines that matter go below this line, one entry per run.

### 2026-11-28, G1line (commit 225ff6d)

The owner ran the G1line item of section 2 on their desktop and answered ✓ for all four steps (the section, the hover with title, summary and region, the click, the restart), and reported that the first read gave 30 items. Not reported, so not recorded: the Void package versions, XFCE, GTK3, Python and the panel's tray host. Nothing else in this file was run.

### 2026-11-29, weather alert triangles and first slide (commits db42c75 and 4d36685)

The owner ran these on their desktop and answered ✓ to each. After db42c75: hovering the forecast slide's warning triangle shows the day's alert text. After 4d36685: on the forecast slide the triangle is level with the digits and a day with rain and an alert shows the triangle with no umbrella; on the first slide the temperature has one decimal, the alert-coloured values are steady, and the arrow that switches slides is white on the alert colour. Not reported, so not recorded: the `›` button's tooltip, how many days ahead the feed goes, whether an alert that spans midnight lands on the right days, a dark theme, the Void package versions, XFCE, GTK3, Python and the panel's tray host. That part of the alert item stays unticked. Nothing else in this file was run.

### 2026-11-29, the `›` button's tooltip (commit 4800104)

The owner reported an alert for the next three days, shown correctly on hovering the button, and then that the forecast slide shows the triangles for it. Not reported, so not recorded: which days and hazard the tooltip named, which days the triangles sat on, how far ahead the feed reaches (an alert that covers three days does not say where the feed stops), and whether an alert that spans midnight lands on exactly the right days. Those stay in the open item. Nothing else in this file was run.

### 2026-11-29, an alert across four days (commit 4e8e3ff)

The owner compared the app with MeteoAlarm for a warning issued 2026-11-29 10:04 (GMT+2) and lasting until 2026-12-02 23:59 (GMT+2), and reported that it is correctly represented in the app on each day. Not reported, so not recorded: the country, the hazard and severity, which of the `›` tooltip and the forecast triangles were compared for each day, and how far ahead the feed itself reaches. That last part stays in the open item. Nothing else in this file was run.

### 2026-12-12, the Watch tab's hover (commits 955d864 and 1a6e84f)

The owner ran the Watch hover item of section 2 on their desktop and answered that all of it was checked and working as intended: the preview on a Watch row, the Budget and Box Office of a film, a series showing neither, no Rated or DVD row on any tab, and, earlier, that the row's own tooltip and the preview do not get in each other's way (so the tooltip stays). The answer gave no figures, so which amounts a film showed is not recorded. Not reported, so not recorded: the Void package versions, XFCE, GTK3, Python and the panel's tray host. Nothing else in this file was run.
