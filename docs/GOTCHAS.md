# Gotchas found the hard way

Read before touching GTK threads, popups, mpv, ffmpeg, yt-dlp, feedparser or anything that has to stay small in memory. Add a line when something costs a session an hour; say how it was found.

- `Path.with_suffix` replaces everything after the last dot, so `Dr. House - S01E01`
  became `Dr.ts`. Build file names by string concatenation.
- A CSS stylesheet with one unknown property is dropped whole (look for "Failed to
  apply CSS styles" in the log). A `Gtk.Popover` cannot leave its window.
  `set_no_show_all` blocks `show_all` on that widget. `Gdk` is main-thread only:
  workers read sizes the main thread stored. A `Gio.FileMonitor` must be kept
  referenced.
- ffmpeg's `-progress` `out_time_ms` is in microseconds. A reader that does not
  drain ffmpeg's output stalls ffmpeg. ffprobe can fail on a stream ffmpeg downloads
  fine. yt-dlp's `--print` makes it quiet unless `--progress` is given.
- `feedparser` resolves a relative `guid` against the feed URL. JSON object keys
  become strings.
- Thread tests: never release a blocked worker until the other side is provably
  waiting (an early release made one test fail one run in eight). Use a generous
  `threading.Timer` or a sequential test, and make poll intervals patchable so tests
  stay fast.
- A memory leak of a rebuilt popup shows only with a full list: with an empty Discover tab it was
  8 KB per rebuild, with 250 titles 8 MB. Measure with real rows and the real `show_popup`, under
  `xvfb-run`, and compare RSS and the number of live accordions (`gc.get_objects()`) after 20
  rebuilds. `Gtk.Window.destroy()` leaves the rows alive when Python objects hold the widgets;
  see the design notes in README.md.
- Telling mpv how to ask for a stream (`playback.mpv_stream_options`): on mpv 0.37 a `Referer` inside `http-header-fields` never
  reaches the site (a `User-Agent` and any other header do), so the Referer and the User-Agent go as mpv's own `referrer=` and
  `user-agent=`; and with yt-dlp installed mpv's `ytdl_hook` asks the address once more without any of the headers (the second
  request in the server's log, with yt-dlp's own User-Agent), so a provider's stream is loaded with `ytdl=no`. A header and a
  subtitle address hold the commas and colons a list option is cut at: every value is escaped by length (`%n%`), and
  `http-header-fields-append` and `sub-files-append` take one item each. Found by running real mpv 0.37.0 and 0.42.0 against a
  local server that answers 403 unless it gets the Referer, the User-Agent and one more header (F2 of FAVOURITES-PLAN.md). Only 0.42 is
  supported now; whether it still drops a `Referer` inside `http-header-fields` was not tried, and the two options do no harm.
- An HLS address whose first segment ffmpeg cannot load (refused, gone, not a video) is taken by mpv's own playlist reader
  next: every segment becomes an entry and mpv runs through them (`3/125`), with none of the entry's headers. A stream is
  loaded with `demuxer=lavf`, so that it fails once instead (seen on mpv 0.42.0, 2026-12-23).
- A video host can answer mpv's request for a playlist with other addresses than this program's (2026-12-23, one episode:
  mpv asked for a piece with a 44-character path, Python's was 152 with a query; the host refused the short one, 403). mpv
  is given a local copy (`hls.local_copy`). ffmpeg, which saves favourites, gets the same copy from a server on 127.0.0.1
  (`hls._Served`), not a file: its CLI refuses `-headers` for a local file, and over HTTP it sends them on to the pieces.
- A connection reset inside a piece of a stream: FFmpeg goes on to the next piece, 10 to 20 s of the film are gone (the
  owner's mpv log, 2026-12-24). `demuxer-lavf-o=reconnect=1,…` (`playback.STREAM_RETRY`) asks for the rest; it reaches the
  pieces because mpv reads the playlist from a file. Of two options of one `loadfile` entry with the same name mpv keeps
  the last, `-append` ones too. A local copy also needs `cache=yes`: mpv read 1 s ahead of it, not 95 s.
- Saving has the same hole and `ffmpeg` exits 0; its CLI's `-reconnect` does not reach the pieces (6.1 and 9.1). So the
  server of `hls._Served` fetches each piece itself (`_fetch_piece`) and the download fails when one cannot be had whole.
- Mock-heavy UI tests are brittle, and most failures after feature work are stub
  fixtures (stubs borrow real methods: `class Stub: method = rt.FluxTray.method`).
  New logic gets pure tests; UI gets a few behaviour tests plus a real-GTK run.
- **mpv says that it could not load an entry only as an event** (`end-file`, reason `error`): no property holds it, and
  `path` shows the entry while it is being tried, so the watcher listens on a connection opened before the `loadfile`
  (`playback._MpvEndings`).
- An event of a `Gtk.ListBox` that started over a button of a row carries the position in the button's window, so
  `get_row_at_y(event.y)` names a row at the top of the list; translate it from `Gtk.get_event_widget(event)` (2026-12-29).
- `trafilatura` reads a GitHub commit page as the site's own words ("You signed in with another tab…", 370 characters,
  longer than most commit messages), so those pages are not downloaded (2026-12-29).
