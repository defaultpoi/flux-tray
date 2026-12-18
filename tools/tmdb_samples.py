#!/usr/bin/env python3
"""Records what TMDb answers, trimmed, so the tests of the media rewrite can be built on real responses.
The sandbox this app is developed in cannot reach TMDb; this runs on your machine, with the `tmdb_key` of
[movies] in your config.conf (the API Read Access Token; [media] in a file the app has not renamed yet). The key is sent as a header and never printed.

    python3 tools/tmdb_samples.py > tmdb-samples.txt            # then paste or attach the file
    python3 tools/tmdb_samples.py --list 8700 > tmdb-samples.txt  # also reads that public list (v4), any list you like

Strings are cut to 60 characters and lists to their first two items; the shape stays whole."""

import argparse
import json
import os
import sys
import urllib.error
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import flux_tray.config as config  # noqa: E402

BASE = 'https://api.themoviedb.org'
SECRET = {'gravatar_hash', 'access_token', 'request_token'}  # never printed: a hash of an email address, the tokens
# (what it is for, path): the calls the rewrite plans to make
CALLS = [
    ('trending, movies and shows together (and people?)', '/3/trending/all/day'),
    ('a film, with its IMDb id (Fight Club is 550)', '/3/movie/550?append_to_response=external_ids'),
    ('a show, with its IMDb id and age rating (Game of Thrones is 1399)', '/3/tv/1399?append_to_response=external_ids,content_ratings'),
    ('a title found by its IMDb id', '/3/find/tt0133093?external_source=imdb_id'),
    ('the seasons of a show', '/3/tv/1399/season/1'),
    ('a search, films and shows together (and people): the search box of Find', '/3/search/multi?query=dune&include_adult=false&page=1'),
    ('a search for films only (no `media_type` in a result?)', '/3/search/movie?query=dune&include_adult=false&page=1'),
    ('a search for shows only (no `media_type` in a result?)', '/3/search/tv?query=dune&include_adult=false&page=1'),
]


def trim(value):
    if isinstance(value, dict):
        return {k: '(removed)' if k in SECRET else trim(v) for k, v in value.items()}
    if isinstance(value, list):
        return [trim(v) for v in value[:2]] + ([f'... {len(value) - 2} more'] if len(value) > 2 else [])
    if isinstance(value, str) and len(value) > 60:
        return value[:60] + '...'
    return value


def get(path, key):
    request = urllib.request.Request(BASE + path, headers={'Authorization': f'Bearer {key}', 'Accept': 'application/json',
                                                           'User-Agent': 'flux-tray-samples'})
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            return json.load(response)
    except urllib.error.HTTPError as error:
        return {'HTTP error': error.code}
    except (OSError, ValueError) as error:
        return {'error': type(error).__name__}


def read_token():
    """The `tmdb_key` of `[movies]`, else of `[media]`: the tools run on the file as it is, before or after the app has
    renamed that section on its first start."""
    key = config.tmdb_key()
    if key:
        return key
    try:
        with open(config.CONFIG_FILE, encoding='utf-8', errors='replace') as f:
            text = f.read()
    except OSError:
        return None
    section = None
    for line in text.split('\n'):
        line = line.strip()
        if line.startswith('[') and line.endswith(']'):
            section = line[1:-1].strip().lower()
        elif section == 'media' and not line.startswith('#'):
            name, sep, value = line.partition('=')
            if sep and name.strip().lower() == 'tmdb_key':
                return value.split('#', 1)[0].strip() or None
    return None


def main():
    parser = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    parser.add_argument('--list', type=int, help='the number of a public TMDb list (themoviedb.org/list/<number>)')
    args = parser.parse_args()
    key = read_token()
    if not key:
        print('no tmdb_key in [movies] of config.conf', file=sys.stderr)
        return 1
    calls = list(CALLS)
    if args.list:
        calls.append((f'public list {args.list}, read with the same token (v4)', f'/4/list/{args.list}?sort_by=vote_average.desc'))
    for what, path in calls:
        print(f'=== GET {path}\n=== {what}')
        print(json.dumps(trim(get(path, key)), indent=1, ensure_ascii=False))
    return 0


if __name__ == '__main__':
    sys.exit(main())
