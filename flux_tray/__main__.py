"""`python3 -m flux_tray` starts the tray app (`--version` and `--report` print and end: see report.py)."""

import sys

from .report import handled

if __name__ == '__main__' and not handled(sys.argv[1:]):
    from .app import main
    main()
