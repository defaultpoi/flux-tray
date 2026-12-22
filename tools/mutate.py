#!/usr/bin/env python3
"""Breaks a file on purpose, runs tests, restores the file, and says whether the tests noticed.

  mutate.py FILE --old 'exact text' --new 'broken text' --test test_x.TestY [--test ...] [--all]

`old` must occur exactly once in FILE (or pass --all to break every occurrence). Exit 0 when the tests FAILED
(the break was caught), 1 when they passed (it was not), 2 when it could not be tried: the tests are run on the unbroken
file first, and one that fails there, or a name that is no test, proves nothing by failing again; neither does a break that
leaves a Python file that does not compile.
Python: FLUX_PYTHON, else .venv/bin/python when it exists (tools/check.sh makes it), else python3; xvfb-run is used when it exists.
"""
import argparse
import glob
import hashlib
import os
import shutil
import subprocess
import sys


def drop_bytecode(path):
    """Deletes the cached bytecode of a source file, whichever Python made it. Python takes cached bytecode for the file's
    when the file has the same size and the same modification second, which a break of the same length that is put back
    within the second has: the next run would then use the broken code (or the original's, for the break)."""
    folder, name = os.path.split(path)
    for cached in glob.glob(os.path.join(folder, '__pycache__', os.path.splitext(name)[0] + '.*.pyc')):
        os.remove(cached)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('file')
    parser.add_argument('--old', required=True)
    parser.add_argument('--new', required=True)
    parser.add_argument('--test', action='append', required=True, help='a test module, class or method, as unittest names it')
    parser.add_argument('--all', action='store_true')
    args = parser.parse_args()

    root = subprocess.run(['git', 'rev-parse', '--show-toplevel'], capture_output=True, text=True).stdout.strip() or os.getcwd()
    path = os.path.abspath(args.file)
    with open(path, encoding='utf-8') as f:
        original = f.read()
    count = original.count(args.old)
    if count == 0 or (count > 1 and not args.all):
        print(f'cannot try: the old text occurs {count} times in {args.file} (it must occur once, or use --all)')
        return 2
    before = hashlib.sha256(original.encode()).hexdigest()
    venv_python = os.path.join(root, '.venv', 'bin', 'python')
    python = os.environ.get('FLUX_PYTHON') or (venv_python if os.path.exists(venv_python) else 'python3')
    command = [python, '-W', 'ignore', '-m', 'unittest', *args.test]
    if shutil.which('xvfb-run'):
        command = ['xvfb-run', '-a', *command]
    broken = original.replace(args.old, args.new) if args.all else original.replace(args.old, args.new, 1)
    if path.endswith('.py') or 'python' in original.partition('\n')[0]:  # compiled by the Python that runs the tests
        compiled = subprocess.run([python, '-c', 'import sys; compile(sys.stdin.buffer.read(), sys.argv[1], "exec")', args.file],
                                  input=broken.encode(), capture_output=True)
        if compiled.returncode != 0:
            print(f'cannot try: the broken file is not valid Python:\n{compiled.stderr.decode(errors="replace").strip()[-2000:]}')
            return 2

    def run_tests():  # no new bytecode: the broken file's would be taken for the original's when it is put back in the same second
        return subprocess.run(command, cwd=os.path.join(root, 'tests'), capture_output=True, text=True,
                              env={**os.environ, 'PYTHONDONTWRITEBYTECODE': '1'})

    unbroken = run_tests()
    if unbroken.returncode != 0:
        print(f'cannot try: the tests fail with nothing broken:\n{(unbroken.stderr + unbroken.stdout).strip()[-2000:]}')
        return 2
    try:
        drop_bytecode(path)  # not the original's bytecode for the broken file
        with open(path, 'w', encoding='utf-8') as f:
            f.write(broken)
        result = run_tests()
    finally:
        with open(path, 'w', encoding='utf-8') as f:
            f.write(original)
        drop_bytecode(path)
    if hashlib.sha256(open(path, 'rb').read()).hexdigest() != before:
        print('WARNING: the file was not restored exactly: check git diff')
        return 2
    lines = [l for l in (result.stderr + result.stdout).strip().splitlines() if l.strip()]
    last = lines[-1] if lines else 'no output'
    if result.returncode != 0:
        print(f'CAUGHT: the tests failed with the break in place ({last})')
        return 0
    print(f'NOT CAUGHT: the tests still pass with the break in place ({last}). They do not cover this behaviour.')
    return 1


if __name__ == '__main__':
    sys.exit(main())
