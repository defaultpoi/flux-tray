"""The app's log. What goes wrong is written to a file, always; what is only worth knowing is shown only when asked.

`_log(message)` is for a problem (and for the recovery from one): a line in LOG_FILE, and on stderr when the
FLUX_TRAY_DEBUG environment variable is set. `_note(message)` is for a message about something that went right: stderr,
and only with FLUX_TRAY_DEBUG. The file is cut at LOG_MAX_BYTES (the old one is kept as `.1`), a message is not written
again within LOG_REPEAT_SECONDS of the last time, the part of an address after its `?` and any token is hidden, and a
log that cannot be written never raises: it must not break what it reports on.
"""

import os
import re
import sys
import threading
import time
import traceback

from .constants import LOG_FILE

LOG_MAX_BYTES = 256 * 1024
LOG_REPEAT_SECONDS = 3600
_log_lock = threading.Lock()
_log_seen = {}  # the text of a message -> when it was last written


def _note(message):
    """A diagnostic that is no problem: to stderr, silent unless FLUX_TRAY_DEBUG is set (e.g.
    `FLUX_TRAY_DEBUG=1 flux-tray`)."""
    if os.environ.get('FLUX_TRAY_DEBUG'):
        print(f'flux-tray: {message}', file=sys.stderr, flush=True)


def _log(message):
    """Something went wrong, or went right again: a line in the log file, and the terminal when FLUX_TRAY_DEBUG is set."""
    _note(message)
    _write_log_file(message)


def _mask_secrets(text):
    """`text` without what must not be kept in a file: the query of an address (OMDb's key is in it), a bearer token and
    a key=value pair that names a key or a token."""
    text = re.sub(r'\bBearer\s+[^\s\'")]+', 'Bearer …', text, flags=re.I)
    text = re.sub(r'(https?://[^\s\'")<>?]+)\?[^\s\'")<>]*', r'\1?…', text)
    return re.sub(r'((?:api_?key|access_?token|token|password|secret)=)[^\s&\'")<>]+', r'\1…', text, flags=re.I)


def _write_log_file(message):
    try:
        text = _mask_secrets(str(message)).strip().replace('\n', '\n    ')  # a traceback stays one block
        now = time.time()
        with _log_lock:
            last = _log_seen.get(text)
            if last is not None and now - last < LOG_REPEAT_SECONDS:
                return
            if len(_log_seen) > 500:
                _log_seen.clear()
            _log_seen[text] = now
            os.makedirs(os.path.dirname(LOG_FILE), exist_ok=True)
            if os.path.exists(LOG_FILE) and os.path.getsize(LOG_FILE) >= LOG_MAX_BYTES:
                os.replace(LOG_FILE, LOG_FILE + '.1')
            with open(LOG_FILE, 'a', encoding='utf-8', errors='replace') as log_file:
                log_file.write(f'{time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(now))} {text}\n')
    except Exception:
        pass  # see the module's docstring


def install_excepthooks():
    """An exception nothing caught, in the main thread or in another, is written to the log file with its traceback and
    then goes where it went before (stderr)."""
    previous, previous_thread = sys.excepthook, threading.excepthook

    def hook(kind, error, trace):
        if not issubclass(kind, (KeyboardInterrupt, SystemExit)):
            _write_log_file('uncaught ' + ''.join(traceback.format_exception(kind, error, trace)))
        previous(kind, error, trace)

    def thread_hook(args):
        if not issubclass(args.exc_type, SystemExit):
            _write_log_file(f'uncaught in thread {getattr(args.thread, "name", "?")}: '
                            + ''.join(traceback.format_exception(args.exc_type, args.exc_value, args.exc_traceback)))
        previous_thread(args)

    sys.excepthook, threading.excepthook = hook, thread_hook
