"""Entry point: ``python -m vlcgamepad_configurador``."""

from __future__ import annotations

import sys


def main(argv: list[str] | None = None) -> int:
    from .ui import run
    return run(argv if argv is not None else sys.argv)


if __name__ == "__main__":
    sys.exit(main())