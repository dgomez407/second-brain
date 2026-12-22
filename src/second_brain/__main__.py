"""Allow running `python -m second_brain`."""

from __future__ import annotations

from second_brain.cli import main

if __name__ == "__main__":
    raise SystemExit(main())
