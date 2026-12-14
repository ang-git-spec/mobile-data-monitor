"""Process entry point for ``python -m mobile_data_monitor`` and the GUI script."""

from __future__ import annotations

import sys
from typing import Sequence


def main(argv: Sequence[str] | None = None) -> int:
    """Start the GTK application and return its exit status."""
    from .app import MobileDataMonitorApp

    app = MobileDataMonitorApp()
    return app.run(list(argv) if argv is not None else sys.argv)


if __name__ == "__main__":  # pragma: no cover - exercised by the real process
    raise SystemExit(main())
