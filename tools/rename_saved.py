#!/usr/bin/env python3
"""Gives the saved songs the file name and the folder they would get if they were saved now: the clean name of the song
(`Artist - Title`, no `(Official Music Video)`), in the folder named after its playlist as [music] names it now.

  rename_saved.py            shows what would be renamed and touches nothing
  rename_saved.py --apply    moves the files, tells media.db, removes the folders that were emptied, writes Saved.m3u again

Quit Flux Tray first: it plays from these files and keeps their paths. Run it again at any time: what is named right is left.
"""
import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.realpath(__file__))))

from flux_tray.app import MEDIA_MIGRATIONS  # noqa: E402
from flux_tray.config import load_music_settings, load_music_sources  # noqa: E402
from flux_tray.constants import MEDIA_DB_FILE  # noqa: E402
from flux_tray.db import open_db  # noqa: E402
from flux_tray.music import MusicStore, rename_saved_songs  # noqa: E402


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    parser.add_argument('--apply', action='store_true', help='do it; without this only the plan is shown')
    args = parser.parse_args(argv)
    if not os.path.exists(MEDIA_DB_FILE):
        print(f'no media.db at {MEDIA_DB_FILE}: nothing is saved yet')
        return 2
    root = load_music_settings()['path']
    try:
        store = MusicStore(open_db(MEDIA_DB_FILE, MEDIA_MIGRATIONS))
        moves = rename_saved_songs(store, root, load_music_sources(), apply=args.apply)
    except Exception as error:
        print(f'stopped: {error!r} (is Flux Tray still running? quit it and run this again)')
        return 2
    for old, new in moves:
        print(f'{os.path.relpath(old, root)}\n   -> {os.path.relpath(new, root)}')
    if not moves:
        print('every saved file already has its name')
    elif args.apply:
        print(f'{len(moves)} renamed; Saved.m3u written again in {root}')
    else:
        print(f'{len(moves)} would be renamed: run it with --apply to do it')
    return 0


if __name__ == '__main__':
    sys.exit(main())
