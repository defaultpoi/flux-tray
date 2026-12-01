#!/usr/bin/env python3
"""Tries, on your machine and in your TMDb account, what the media rewrite wants to do with lists, so the plan rests on
answers and not on documentation: the v4 sign-in, creating a list, adding items with a comment, reading the list back with
the app's own token (the Read Access Token of `tmdb_key`), editing a comment, removing an item, whether a private list can
be read with that token, and whether the watchlist can (it only reads it).

    python3 tools/tmdb_probe.py > tmdb-probe.txt    # it asks you to approve in a browser; then paste or attach the file
    python3 tools/tmdb_probe.py --only private      # just the private-list part
    python3 tools/tmdb_probe.py --only direct       # no sign-in at all: can the Read Access Token write by itself?

It makes two lists called "flux probe ..." and deletes them again, and the user token it gets is revoked at the end, in every
case. Your watchlist is read, never changed. Neither token is printed. It only prints; no display is needed."""

import argparse
import json
import os
import sys
import urllib.error
import urllib.request
import webbrowser

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tmdb_samples import BASE, trim  # noqa: E402
from flux_tray.config import tmdb_key  # noqa: E402

APPROVE = 'https://www.themoviedb.org/auth/access?request_token='
ITEMS = [{'media_type': 'movie', 'media_id': 550}, {'media_type': 'tv', 'media_id': 1399},
         {'media_type': 'tv', 'media_id': 42009}, {'media_type': 'movie', 'media_id': 603}]
COMMENTS = [{'media_type': 'movie', 'media_id': 550, 'comment': 'track'},
            {'media_type': 'tv', 'media_id': 42009, 'comment': 'Track from S02E05, watch with a friend'}]


def call(base, method, path, token, body=None):
    data = None if body is None else json.dumps(body).encode()
    headers = {'Authorization': f'Bearer {token}', 'Accept': 'application/json', 'User-Agent': 'flux-tray-probe'}
    if data is not None:
        headers['Content-Type'] = 'application/json;charset=utf-8'
    request = urllib.request.Request(base + path, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            raw = response.read()
            return response.status, (json.loads(raw) if raw.strip() else {})
    except urllib.error.HTTPError as error:
        try:
            return error.code, json.loads(error.read() or b'{}')
        except ValueError:
            return error.code, {}
    except (OSError, ValueError) as error:
        return None, {'error': type(error).__name__}


class Probe:
    def __init__(self, base, read, user, account):
        self.base, self.read, self.user, self.account = base, read, user, account
        self.summary, self.made = [], []

    def step(self, label, method, path, token, body=None, quiet=False):
        status, payload = call(self.base, method, path, token, body)
        shown = path.replace(self.account, '{account}') if self.account else path
        print(f'\n=== {label}\n=== {method} {shown} -> HTTP {status}')
        if not quiet:
            print(json.dumps(trim(payload), indent=1, ensure_ascii=False))
        self.summary.append((label, status))
        return status, payload

    def comments_of(self, list_id, label):
        """What the app would read: the list, with the Read Access Token."""
        status, payload = self.step(label, 'GET', f'/4/list/{list_id}?sort_by=original_order.asc', self.read, quiet=True)
        if status == 200:
            print('items:', [f"{i.get('media_type')}:{i.get('id')}" for i in payload.get('results', [])])
            print('comments, whole:', json.dumps(payload.get('comments'), ensure_ascii=False))
        else:
            print(json.dumps(trim(payload), indent=1))
        return status, payload

    def make_list(self, name, public, who=None, label=None):
        who = who or self.user
        status, payload = self.step(label or f'create a {"public" if public else "private"} list', 'POST', '/4/list', who,
                                    {'name': name, 'iso_639_1': 'en', 'iso_3166_1': 'US', 'public': public,
                                     'description': 'made by tools/tmdb_probe.py of flux-tray; it deletes itself'})
        list_id = payload.get('id')
        if list_id:
            self.made.append(list_id)
            status, answer = self.step('what the new list says about itself', 'GET', f'/4/list/{list_id}', who, quiet=True)
            print(f'it says public: {answer.get("public")} (asked for {public})')
            if status == 200 and bool(answer.get('public')) != public:
                self.step('set it with an update', 'PUT', f'/4/list/{list_id}', who, {'name': name, 'public': public}, quiet=True)
                _, answer = self.step('what the list says now', 'GET', f'/4/list/{list_id}', who, quiet=True)
                print(f'it says public: {answer.get("public")}')
        return list_id

    def run_private(self):
        private = self.make_list('flux probe (private)', False)
        if private:
            self.step('add an item to the private list', 'POST', f'/4/list/{private}/items', self.user, {'items': ITEMS[:1]})
            self.comments_of(private, 'read the PRIVATE list with the READ token')
            self.step('read the private list with the USER token', 'GET', f'/4/list/{private}', self.user, quiet=True)

    def run_direct(self):
        """Writes with the Read Access Token alone, no sign-in: a list is made, filled, commented, read back and deleted."""
        list_id = self.make_list('flux probe (direct)', True, who=self.read, label='create a list with the READ token alone')
        if list_id:
            self.step('add two items with the READ token alone', 'POST', f'/4/list/{list_id}/items', self.read, {'items': ITEMS[:2]})
            self.step('comment one with the READ token alone', 'PUT', f'/4/list/{list_id}/items', self.read, {'items': COMMENTS[:1]})
            self.comments_of(list_id, 'read it back with the READ token')

    def run(self):
        self.step('your lists, with the user token', 'GET', f'/4/account/{self.account}/lists', self.user)
        self.step('your lists, with the READ token', 'GET', f'/4/account/{self.account}/lists', self.read)
        public = self.make_list('flux probe (public)', True)
        if public:
            self.step('add four items, no comment', 'POST', f'/4/list/{public}/items', self.user, {'items': ITEMS})
            self.step('give two of them a comment, in one call', 'PUT', f'/4/list/{public}/items', self.user, {'items': COMMENTS})
            self.comments_of(public, 'read the public list with the READ token (what the app does)')
            status, _ = self.step('edit a comment: movie 550 from track to seen', 'PUT', f'/4/list/{public}/items', self.user,
                                  {'items': [{'media_type': 'movie', 'media_id': 550, 'comment': 'seen'}]})
            if status is None or status >= 300:
                self.step('edit a comment, second try with POST', 'POST', f'/4/list/{public}/items', self.user,
                          {'items': [{'media_type': 'movie', 'media_id': 550, 'comment': 'seen'}]})
            self.comments_of(public, 'read it again with the READ token')
            self.step('is movie 550 on the list?', 'GET', f'/4/list/{public}/item_status?media_id=550&media_type=movie', self.user)
            self.step('remove movie 603', 'DELETE', f'/4/list/{public}/items', self.user,
                      {'items': [{'media_type': 'movie', 'media_id': 603}]})
            self.comments_of(public, 'read it once more: 603 should be gone')
        self.run_private()
        for kind in ('tv', 'movie'):
            self.step(f'your {kind} watchlist with the USER token (read only)', 'GET', f'/4/account/{self.account}/{kind}/watchlist',
                      self.user)
        self.step('your tv watchlist with the READ token', 'GET', f'/4/account/{self.account}/tv/watchlist', self.read)

    def clean_up(self):
        for list_id in self.made:
            self.step(f'delete the list {list_id}', 'DELETE', f'/4/list/{list_id}', self.user, quiet=True)
        if self.user != self.read:
            self.step('revoke the user token', 'DELETE', '/4/auth/access_token', self.read, {'access_token': self.user}, quiet=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    parser.add_argument('--base', default=BASE, help='for the tests of this tool only')
    parser.add_argument('--only', choices=['private', 'direct'], help='only the private-list part (what is left to try after a first run)')
    parser.add_argument('--yes', action='store_true', help='do not wait for Enter (for the tests of this tool only)')
    args = parser.parse_args()
    read = tmdb_key()
    if not read:
        print('no tmdb_key in [media] of config.conf', file=sys.stderr)
        return 1
    if args.only == 'direct':  # no sign-in: nothing to approve, nothing to revoke
        probe = Probe(args.base, read, read, '')
        try:
            probe.run_direct()
        finally:
            probe.clean_up()
        print('\n=== summary')
        for label, status in probe.summary:
            print(f'HTTP {status}  {label}')
        return 0
    if not args.yes:
        print('This signs in to TMDb (you approve in a browser), makes two lists called "flux probe ..." in your account, adds\n'
              'items to them, reads them back, reads your watchlist (never changes it), deletes the lists and revokes the token.\n'
              'Press Enter to start, Ctrl-C to stop.', file=sys.stderr)
        input()
    status, answer = call(args.base, 'POST', '/4/auth/request_token', read, {})
    request_token = answer.get('request_token')
    print(f'=== POST /4/auth/request_token -> HTTP {status}')
    if not request_token:
        print(json.dumps(trim(answer), indent=1))
        return 1
    address = APPROVE + request_token
    opened = False
    if not args.yes:
        try:
            opened = webbrowser.open(address)
        except webbrowser.Error:
            pass
    print(('Your browser was asked to open the approval page; sign in and approve.' if opened else
           f'Open this address, sign in, approve:\n  {address}') +
          '\nDo not paste this part anywhere: the address holds your API key.', file=sys.stderr)
    if not args.yes:
        print('Press Enter when you have approved it.', file=sys.stderr)
        input()
    status, answer = call(args.base, 'POST', '/4/auth/access_token', read, {'request_token': request_token})
    user, account = answer.get('access_token'), answer.get('account_id')
    print(f'=== POST /4/auth/access_token -> HTTP {status}; got a user token: {bool(user)}; got an account id: {bool(account)}')
    if not (user and account):
        print(json.dumps(trim(answer), indent=1))
        return 1
    probe = Probe(args.base, read, user, account)
    try:
        probe.run_private() if args.only == 'private' else probe.run()
    finally:
        probe.clean_up()
    print('\n=== summary')
    for label, status in probe.summary:
        print(f'HTTP {status}  {label}')
    return 0


if __name__ == '__main__':
    sys.exit(main())
