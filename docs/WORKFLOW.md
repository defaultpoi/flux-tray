# Running things in a session

What to do and where to look is in [AGENTS.md](../AGENTS.md); this page is the reference for the machinery.

## Checks

`tools/check.sh` runs what CI runs, plus `tools/`: one line per step, failing tests by name, the full logs in
`/tmp/flux-check-*.log`. The first run makes `.venv` with Python 3.14 (`tools/check.sh setup` does only that). On 2026-11-27, in
the sandbox, the whole script took about 40 s. It needs the system libraries, which the sandbox installs as root (there is no sudo):

```
apt-get update && apt-get install -y xvfb gir1.2-gtk-3.0 libgirepository1.0-dev libcairo2-dev pkg-config gcc ffmpeg openbox xdotool imagemagick
```

The one mpv the app supports is 0.42; the sandbox's apt mpv is older, so mpv comes from conda-forge (no root needed) and goes first on the `PATH`:

```
python3 -c "import urllib.request,tarfile,io;tarfile.open(fileobj=io.BytesIO(urllib.request.urlopen('https://conda.anaconda.org/conda-forge/linux-64/micromamba-2.10.0-0.tar.bz2').read()),mode='r:bz2').extract('bin/micromamba','/tmp/mm')"
chmod +x /tmp/mm/bin/micromamba && MAMBA_ROOT_PREFIX=/tmp/mamba /tmp/mm/bin/micromamba create -y -q -p /tmp/mpv-env -c conda-forge --override-channels mpv=0.42
export PATH=/tmp/mpv-env/bin:$PATH   # then: mpv --version says 0.42.0
```

(`micromamba-2.10.0-0` was the newest on 2026-12-17; the python in `.venv` is still `uv`'s 3.14, with GTK from apt as CI has it.)

A tool call is cut off after five minutes, and a background job started inside one is killed when the call ends. Start a long job
detached and poll it in short calls: `(setsid nohup tools/check.sh setup >/tmp/setup.log 2>&1 &)`.

One module: `cd tests && xvfb-run -a ../.venv/bin/python -W default -m unittest test_network` (running
`unittest tests/test_x.py` from the root fails on the facade import). Keep the `-W default`: with no `-W` option unittest sets
its own filter, which comes before the one that makes a deprecation raised in `flux_tray` an error (`tests/facade.py`), and the test
that checks it skips.

The tests of the browser window (`test_browsercatch`, `TestTheWholeWayWithARealWindow` in `test_ui_following`) drive a real headless
Chromium through Playwright and skip without it; `tools/check.sh` does not put Playwright in `.venv`. The sandbox has a Chromium in
`/opt/pw-browsers` (a headless shell: no visible window can be shown) and Playwright for the system Python, whose version
the browser's build goes with (1.63.0 with Chromium 1243): `uv pip install --python .venv/bin/python playwright==1.63.0` (look at the
version of the system's one with `pip list | grep playwright`). A newer Playwright wants a newer browser build, which the sandbox cannot download.

One test of `test_article` runs the real `trafilatura` and skips without it, as in CI: `uv pip install --python .venv/bin/python trafilatura`.

Tests that need `mpv` skip when it is missing, so a run without it says "skipped",
not "passed". A fix comes with a test that fails on the old code: run the test
against the old code and watch it fail.

Code that starts a process, opens a socket, draws, or touches time or media is also
run for real, because mocked tests have missed real bugs in mpv, ffmpeg, yt-dlp and
the GTK popup. The earlier harness for that: build `FluxTray()` with a temporary
`HOME` (seeded `config.conf`, `state.json`, an mpv config with
`ao=null`), drive it from a thread with `GLib.idle_add` helpers, run under
`xvfb-run -a -s '-screen 0 1368x768x24'` with `openbox`, screenshot with
`import -window root`, click with `xdotool` at coordinates from
`widget.translate_coordinates`. It needs `mpv openbox xdotool imagemagick`.

## CI, read from outside

`GITHUB_TOKEN="$TOKEN" python3 tools/ci.py` waits for the run of `HEAD` (or of a commit given to it) and prints passed, or the
failed jobs and tests; exit 2 means it could not tell yet, so run it again. What it does:

The log of a job cannot be read from outside, so CI prints each failing test as an
annotation: `GET /repos/<owner>/<repo>/commits/<sha>/check-runs`, then
`/check-runs/<id>/annotations`. Poll `actions/runs?head_sha=<sha>` for the result.
A sandbox tool call is cut off after five minutes, so poll in short calls.

CI's runner can have a newer library than the sandbox. A failure that does not
reproduce locally may be that: `GLib.unix_signal_add` was missing there, which made
`mock.patch.object` raise before four tests ran (hide the attribute to reproduce it).

## What the sandbox cannot reach

Package mirrors, GitHub and a few similar hosts only. archive.org, YouTube, Plex,
the streaming sites behind the media plugins and the real desktop are out of reach:
anything about them is unverified until the owner pastes output from their machine.
Design diagnostics for that so they mask URLs and tokens.
It does reach the Ubuntu mirrors (`apt-get`), PyPI and the GitHub downloads `uv` uses for Python 3.14, which is why `tools/check.sh` can run in full here.
