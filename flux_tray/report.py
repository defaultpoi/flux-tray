"""`flux-tray --version` and `flux-tray --report`: what a bug report needs, printed without starting the app (no GTK, and
nothing is written: the database is opened read-only)."""

import os
import re
import sqlite3
import subprocess
from urllib.parse import quote

from .constants import LOG_FILE, MEDIA_DB_FILE
from .log import _mask_secrets

REPORT_LOG_LINES = 50
_CHECKOUT = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))


def version_line():
    """`flux-tray <commit> (<its date>)` of the checkout the app runs from."""
    try:
        run = subprocess.run(['git', '-C', _CHECKOUT, 'log', '-1', '--format=%h (%cs)'], capture_output=True,
                             encoding='utf-8', errors='replace', timeout=10)
        said = run.stdout.strip() if run.returncode == 0 else ''
    except (OSError, subprocess.SubprocessError):
        said = ''
    return f'flux-tray {said or "(commit unknown)"}'


def _runs_the_app(words):
    """Whether this command line is a running tray: Python on the `flux-tray` script, or `-m flux_tray`."""
    if len(words) < 2 or not os.path.basename(words[0]).startswith('python'):
        return False
    if any(word.startswith('--') for word in words[1:]):  # this report, or `--version`
        return False
    return any(os.path.basename(word) == 'flux-tray' for word in words[1:]) or ('-m' in words and 'flux_tray' in words)


def memory_lines(proc='/proc'):
    """The resident memory of each running tray."""
    lines = []
    try:
        pids = sorted((name for name in os.listdir(proc) if name.isdigit()), key=int)
    except OSError:
        pids = []
    for pid in pids:
        try:
            with open(os.path.join(proc, pid, 'cmdline'), 'rb') as cmdline:
                words = cmdline.read().decode('utf-8', 'replace').split('\0')
            if not _runs_the_app([w for w in words if w]):
                continue
            with open(os.path.join(proc, pid, 'status'), encoding='utf-8', errors='replace') as status:
                kilobytes = next(int(line.split()[1]) for line in status if line.startswith('VmRSS:'))
        except (OSError, StopIteration, ValueError, IndexError):
            continue  # it ended meanwhile
        lines.append(f'memory: {kilobytes / 1024:.0f} MB (process {pid})')
    return lines or ['memory: the app is not running']


def database_lines(path=MEDIA_DB_FILE):
    """How many rows each table of media.db has."""
    if not os.path.exists(path):
        return ['media.db: not there']
    try:
        database = sqlite3.connect(f'file:{quote(path)}?mode=ro', uri=True, timeout=5)
        try:
            names = [row[0] for row in database.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%' ORDER BY name")]
            counts = [f'  {name}: {database.execute(f"SELECT count(*) FROM {name}").fetchone()[0]}' for name in names]
        finally:
            database.close()
    except sqlite3.Error as error:
        return [f'media.db: cannot be read ({error})']
    return ['media.db (rows):', *counts]


def mask_addresses(text):
    """`text` with every address cut to its site, and secrets hidden."""
    return re.sub(r'\b([a-z][a-z0-9+.-]*://)(?:[^\s/\'"<>@]*@)?([^\s/?#\'"<>)]*)[/?#][^\s\'"<>)]*', r'\1\2/…',
                  _mask_secrets(text), flags=re.I)


def log_lines(path=LOG_FILE):
    try:
        with open(path, encoding='utf-8', errors='replace') as log_file:
            lines = log_file.read().splitlines()[-REPORT_LOG_LINES:]
    except OSError:
        return ['log: none']
    return [f'log (last {len(lines)} lines):', *(mask_addresses(line) for line in lines)]


def handled(arguments):
    """Prints what `--version` or `--report` asks for. False when neither is asked: the app is to start."""
    if '--report' in arguments:
        print('\n'.join([version_line(), *memory_lines(), *database_lines(), *log_lines()]))
    elif '--version' in arguments:
        print(version_line())
    else:
        return False
    return True
