"""Process entry point for ``python -m mobile_data_monitor`` and the GUI script."""

from __future__ import annotations

import sys
from typing import Sequence


def main(argv: Sequence[str] | None = None) -> int:
    """Start the GTK application and return its exit status.

    ``--demo-mode`` and ``--demo-seconds N`` are test-only switches used by the
    real-process resource-budget verification. They select synthetic adapters and
    an in-memory database, never a real interface.
    """
    args = list(sys.argv[1:] if argv is None else argv)
    demo_mode = "--demo-mode" in args
    if demo_mode:
        args.remove("--demo-mode")
    demo_seconds = 60
    if "--demo-seconds" in args:
        index = args.index("--demo-seconds")
        try:
            demo_seconds = int(args[index + 1])
        except (IndexError, ValueError):
            demo_seconds = 60
        del args[index : index + 2]

    from .app import MobileDataMonitorApp

    app = MobileDataMonitorApp(demo_mode=demo_mode, demo_seconds=demo_seconds)
    return app.run([sys.argv[0], *args])


if __name__ == "__main__":  # pragma: no cover - exercised by the real process
    raise SystemExit(main())
