"""Module entry point for `python -m tv_remote`."""

from __future__ import annotations

import sys

from tv_remote.app import main

if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
