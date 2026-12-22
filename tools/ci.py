#!/usr/bin/env python3
"""Waits for CI's run of a pushed commit and says how it went, with the failing tests by name.

  tools/ci.py [COMMIT] [--wait SECONDS]      COMMIT: HEAD by default

Exit 0 when it passed, 1 when it failed, 2 when that could not be told (still running after --wait, or GitHub did not
answer: run it again). GITHUB_TOKEN in the environment, when set, is sent as a header and nowhere else; without it GitHub
allows 60 requests an hour for one address, which a shared one can have used up.
"""
import argparse
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request

API = 'https://api.github.com/repos/defaultpoi/flux-tray/'
POLL_SECONDS = 20


def get(path):
    headers = {'Accept': 'application/vnd.github+json'}
    token = os.environ.get('GITHUB_TOKEN')
    if token:
        headers['Authorization'] = 'Bearer ' + token
    with urllib.request.urlopen(urllib.request.Request(API + path, headers=headers), timeout=30) as answer:
        return json.load(answer)


def failures(sha):
    """The lines that say what failed: each job that did not pass, and the errors it annotated."""
    lines = []
    for job in get(f'commits/{sha}/check-runs')['check_runs']:
        if job['conclusion'] != 'success':
            lines.append(f'{job["name"]}: {job["conclusion"]}')
            lines += ['  ' + note['message'] for note in get(f'check-runs/{job["id"]}/annotations')
                      if note['annotation_level'] == 'failure']
    return lines


def wait_for(sha, wait):
    """(exit code, what to print)."""
    end = time.monotonic() + wait
    while True:
        runs = get(f'actions/runs?head_sha={sha}')['workflow_runs']
        if runs and all(run['status'] == 'completed' for run in runs):
            if all(run['conclusion'] == 'success' for run in runs):
                return 0, f'CI passed for {sha[:7]}'
            return 1, '\n'.join([f'CI FAILED for {sha[:7]}', *failures(sha)])
        if time.monotonic() + POLL_SECONDS > end:
            return 2, f'CI has not finished for {sha[:7]}: ' + ('still running' if runs else 'no run yet (is it pushed?)')
        time.sleep(POLL_SECONDS)


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument('commit', nargs='?', default='HEAD')
    parser.add_argument('--wait', type=int, default=270, help='seconds (a tool call of a session is cut off at 300)')
    args = parser.parse_args(argv)
    try:
        sha = subprocess.run(['git', 'rev-parse', '--verify', args.commit + '^{commit}'], cwd=os.path.dirname(os.path.abspath(__file__)),
                             check=True, capture_output=True, text=True).stdout.strip()
        code, said = wait_for(sha, args.wait)
    except subprocess.CalledProcessError:
        code, said = 2, f'no such commit here: {args.commit}'
    except urllib.error.HTTPError as error:
        hint = ' (rate limit or token: is GITHUB_TOKEN set and good?)' if error.code in (401, 403, 429) else ''
        code, said = 2, f'GitHub answered {error.code} {error.reason}{hint}'
    except OSError as error:
        code, said = 2, f'GitHub could not be reached: {error}'
    print(said)
    return code


if __name__ == '__main__':
    sys.exit(main())
