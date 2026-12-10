# Plan: a film that only mfw09.org has, downloaded through a browser window the owner uses

Written 2026-12-08 against commit `31df4fe`. A fresh chat implements it one stage at a time, one commit each
([AGENTS.md](../AGENTS.md): over about 200 lines, plan first); all of its stages (S0 to S5, section 5) are built, one commit each,
from 2026-12-09: S0 passed that day on the owner's machine, and S1 to S5 were built with the forks of section 7 at their defaults.
The commits: S0's record `956db5d`, S1 `52931d9`, S2 `9b2bf67`, S3 `09639b7`, S4 `c9cc531`, S5 `2bbfd15`.
After the build, on the owner's word that it works and that the downloads should be `.ts`: the `browser` request got an optional `ext`
(kept when it starts with a dot, as the extension of the saved video, like a video's own), `_library_files_from_browser` hands it on and
`fsonline_one` asks for `.ts`; before that the films fetched through the window were saved as HLS's default, `.mkv`.
What is still open is the desktop check (XFCE-VALIDATION section 3), and section 6 is what is not verified.

## 1. What is known (from output the owner pasted on 2026-12-08; hosts and paths only, the sandbox cannot reach these sites)

1. `fjord-2026-online-subtitrat` and `resident-evil-2026-online-subtitrat` each list two servers. kaembed.net answers `404`,
   "Sorry This video not found!", for both. mfw09.org answers `200` with a page of about 2.9 kB titled "Byse Frontend": an app shell,
   no `m3u8`, no `player.setup`, no packed script. So `_extract_vidmoly_m3u8` finds nothing and `resolve` raises
   "No server gave a stream (kaembed.net: HTTP 404; mfw09.org: no stream in its page)". `yt-dlp` 2026.12.06 reads neither host
   (`404`; `Unsupported URL`).
2. In a real window (Playwright's Chromium, driven by a capture script, the film's embed link opened with the film page as referer)
   the player did, in this order: `GET /api/videos/<id>/embed/details` and `/embed/settings`; `POST /api/videos/access/challenge`
   and `/access/attest` (a nonce signed with a key the page makes, plus the browser's details; the answer is a token and a
   `confidence` of 0.55); `POST .../embed/captcha` (a proof-of-work puzzle) and `/embed/captcha/verify`; `POST .../embed/playback`
   with an `x-captcha-token` header (an encrypted answer, AES-256-GCM, 30 key parts); then the stream: `GET master.m3u8` on an edge
   CDN, its query parameters named `t, s, e, f, srv, asn, sp, p`, then `index-v1-a1.m3u8` and plain `seg-N-v1-a1.ts`. No key request
   was seen. `/embed/settings` said `download_allowed: True`.
3. The timing: the owner pressed play at about 11.9 s; the challenge, attest, captcha, verify and playback requests followed
   within 0.7 s, so the page's own script ran them with no pause in which a person could act; the master playlist was asked for at
   14.6 s and the first segment at 14.8 s. This run was one film, one window, one day.
4. A Playwright-driven Chromium ran on the owner's Void machine on 2026-12-08, from a venv with the system packages.

## 2. The rule of this design

The app never solves, replays, forges or skips a check of the host. A real browser window runs the host's own page, with the
owner pressing play and doing whatever else the page asks of a person, as the host intends. The app only reads the address of the
stream that the window itself asks for, closes the window and downloads. A host whose checks a person cannot pass in a window is
not covered by this feature. Nothing in the code reads the player's script, the encrypted
answer or the captcha.

## 3. Decisions of the owner (2026-12-08, "go" to the defaults offered)

1. When no server the plugin can read gives a stream, but mfw09.org lists the film, the app opens a browser window on that
   player. The owner presses play (and solves whatever the page puts in front of a person). The app takes the stream address, closes the window and downloads it with
   ffmpeg like any other film.
2. The window is a Chromium driven by Playwright. Playwright is an optional dependency, imported only when this runs; the
   installed `chromium` may be used instead of Playwright's own. (Offered and not taken: the owner pastes the `.m3u8` address from
   DevTools, which needs no dependency.)
3. It happens only when no other server gives a stream, not as a menu entry on every row.
4. Plan first; a fresh chat builds it.

## 4. Design

1. **Provider contract (additive).** `resolve(episode)` may return `{'browser': {'page', 'referer', 'match'}, 'subs': [...]}`
   instead of `{'video': ..., 'subs': ...}`. `page` is an http(s) address, `referer` optional, `match` a regex for the stream's
   address (default `\.m3u8`). Providers that do not use it are unchanged, so there is no migration, but there is a test and a
   paragraph in the README's "Media plugins" (CONTRIBUTING: the plugin contract). `providers.normalize_resolution(result)`
   returns `('files', files)` or `('browser', request)`, checked like `normalize_files`.
2. **`flux_tray/browsercatch.py` (no GTK).** `catch_stream(request, cancelled=None, state=None, timeout=300)` returns
   `{'url', 'headers'}` where `headers` are the `User-Agent`, `Referer` and `Origin` the window sent for that request. It opens a
   visible window on `page` with `referer`, listens to the responses of the whole context (pop-ups from the player's ads included),
   and ends at the first URL that matches. It closes the window at once, because the address is signed and expires (`e=`). It
   raises `ValueError` with one plain sentence for: Playwright or a browser missing (and how to install it), the window closed
   before a stream appeared, nothing within `timeout`, cancelled. One window at a time (a lock). It prints and logs no address.
3. **The plugin (`fsonline_one.resolve`).** When no server gave a stream and mfw09.org was one that failed with "no stream in
   its page", return the browser request: `page` is that embed link, `referer` the film page. The host is a constant of the
   plugin. The messages say more: kaembed.net's `404` reads "has no such video"; an app-shell page reads "needs a browser check".
4. **The app (`ui/following.py`, `_download_library_episode`).** It runs on the download queue's thread, so waiting there does not
   block GTK. A `browser` resolution shows the row "Waiting for the browser: press play in its window" (read `dlqueue.py`
   for how a row gets a status text), then goes the way of any HLS resolve: `normalize_files` with the captured headers, the same
   `download_episode`. Cancelling while it waits closes the window and leaves no file.

## 5. Stages (one commit each, tests with each)

- **S0, on the owner's machine, no code in the repo.** Show that the address the window got can be downloaded by ffmpeg outside
  the browser with the headers the browser sent: the address carries `asn` and a signature, and if the host ties it to the browser
  (user agent, TLS, session), this whole feature fails. The assistant writes a one-command probe (capture, then
  `ffmpeg -t 10 -c copy` to a temporary file) whose output hides every address; the owner pastes it. Record the result in
  STATUS.md. Stop here if it fails.
  **Done 2026-12-09, passed** (the owner's output, recorded in STATUS.md): the first playlist the window asked for was a media
  playlist (no variants) of 878 segments, 8774 s, `ENDLIST`, no `#EXT-X-KEY`; the playlist and the first, second and last
  segments answered `200` outside the browser with the headers the window sent (`origin`, `referer`, `user-agent`), the
  segments were MPEG-TS, and `ffmpeg -t 10 -c copy` wrote 10.083 s. The playlist also answered `200` with no header at all (the
  segments were not tried that way), so the headers matter less than feared; `catch_stream` still hands them over, which costs
  nothing. Parameter `e` was the number `10800`, as small as a lifetime in seconds (3 h) and nothing like a clock time; the film
  is 8774 s long. Whether `e` is a lifetime is not known.
- **S1, the contract.** `normalize_resolution`, README, a test that fails without it. **Done 2026-12-09.** `normalize_resolution(result)`
  returns `('files', files)` or `('browser', request)`, where `request` is `{'page', 'match', 'subs'}` and `referer` when given (the
  subtitles ride beside it, for the stage that downloads); a `page` that is not an http(s) address, or a `match` that does not
  compile, raises `ValueError` (a bad `match` is not turned into the default), an unusable `referer` is dropped, and a `video` wins
  over a `browser` when both are given. README's "Providers" has the paragraph.
- **S2, `browsercatch.py`.** Tested against a local server with a page that asks for a playlist after a click, in a real
  headless Chromium (the sandbox has Playwright and Chromium; tests skip when either is missing, like the mpv ones). Run for
  real, not mocked.
  **Done 2026-12-09.** `catch_stream(request, cancelled=None, state=None, timeout=300, *, profile=None)` as section 4 says;
  `state(stage)` is told `'starting'` and then `'waiting'` (S4 turns the second into the row's text); the owner's time starts
  when the page is open; the first answer with a 2xx status to a matching request ends it (an answer that failed does not);
  it ends with `ValueError` when the page's own window closes (a pop-up closing does not count); the profile is
  `constants.BROWSER_PROFILE_DIR`. The tests run a real headless Chromium against a local server; the sandbox's "headed"
  Chromium is the headless shell under another name, so a visible window was not run here.
- **S3, the plugin and its messages.** Tested with the fake servers of `test_fsonline*`. **Done 2026-12-09.** `resolve` goes through
  every server as before; a server of `BROWSER_HOSTS` (`('mfw09.org',)`, the fork's default; the host or a subdomain of it) whose page
  has no stream is remembered, and only when no server gave a stream is the answer `{'browser': {'page': that embed link, 'referer':
  the title's page}, 'subs': [...]}` (the subtitles that link names, as for a stream; no `match`, so `\.m3u8`). A named player that
  failed another way (403, 500, a dead connection) is not opened in a window. kaembed.net's `404` now reads `has no such video
  (HTTP 404)`. The words "needs a browser check" the plan gave to an app-shell page are not in the code: such a page ends in
  the window request, never in an error, so there is no message to put them in.
- **S4, the queue and the row.** Waiting text, cancel, every error above; FEATURES row. **Done 2026-12-09.** `_download_library_episode` takes
  the provider's answer through `normalize_resolution`; for a `browser` request `_library_files_from_browser` runs `catch_stream` on the
  queue's thread with the job's `cancelled` and a `state` that puts `browser` ('starting', then 'waiting') in the job's state (cleared
  when the window is over, whatever came of it), then hands the captured address and headers, with the request's subtitles, to
  `normalize_files` and the same `download_episode`. The row says `opening browser`, then `press play` (tooltip: "Waiting for the
  browser: press play in its window"). **Not in the plan:** a window that was not used (closed, page not opened, nothing played in
  time, no Playwright) fails the download and puts it in `_library_by_hand`; `_plan_library_downloads` skips those, because the plan
  runs at every check and would open a window each time. A click on the row (it enqueues the download at the front) clears the mark
  and tries again, and the row's tooltip says so; a success and *Stop tracking* clear it too, and a cancel never sets it. While a
  window waits the queue's single worker is busy, so the other downloads wait, up to 5 minutes.
- **S5, docs.** README (what the owner sees, how to install Playwright or `chromium` on Void), FEATURES, BACKLOG, STATUS. **Done 2026-12-09.**
  README: a Requirements entry (a venv that sees the system packages, `pip install playwright`, `python -m playwright install chromium`
  or the system's `chromium`, and the app started with that venv's Python), a feature entry, the layout; FEATURES (rows F24, F55, F69,
  F70, F72 and the desktop column of F72); XFCE-VALIDATION section 3 has the check, still open; ARCHITECTURE and AGENTS name the module;
  WORKFLOW says how to run the real-window tests; STATUS has what was run and what was not; BACKLOG's line is the open check and a question.

## 6. Not verified

- Whether `e=10800` is a lifetime in seconds, and so whether a download that takes longer than that could outlast its address.
  The capture is made when the download's job starts, not when it is queued (section 4, point 4), so the address is fresh then;
  how long the download takes on the owner's line is not known.
- Whether a second film within 30 minutes asks for the check again (the captcha token said `expires_in: 1800`); a persistent profile
  may make the host remember the device. Unknown until tried.
- Whether every visitor gets through as the run in section 1 did: the host scored that browser `confidence: 0.55`, and a different
  browser, profile or network may be asked for more, or turned away. If the window then shows something a person cannot pass, this
  feature stops there (section 2).
- Everything about mfw09.org beyond section 1: the sandbox cannot reach it, and it may change its player. This design reads only
  what the window asks for, so a new player needs no change as long as a person can pass its check.

## 7. Forks (the owner said on 2026-12-09 to build with the defaults; the first choice of each is the one built)

- A persistent browser profile under `~/.cache/flux-tray/browser` (default) or a fresh one every time.
- The host list: mfw09.org only (default) or any host the plugin cannot read.
- The window is closed when a download fails (default), or left for the owner to look at.
