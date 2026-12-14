"""Shared pytest fixtures.

The suite is offline and deterministic: real GTK windows are only created when explicitly marked
and a display is reachable. UI smoke tests skip without a display unless
``MDM_REQUIRE_DISPLAY=1`` is set, in which case they fail so CI cannot silently skip them.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

FIXTURES_DIR = Path(__file__).resolve().parent / "fixtures"
if str(FIXTURES_DIR) not in sys.path:
    sys.path.insert(0, str(FIXTURES_DIR))


def display_available() -> bool:
    """Return True when a GTK-compatible display socket is advertised."""
    return bool(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))


def require_display_or_skip() -> None:
    """Skip optional UI tests without a display, but fail when the CI gate is armed."""
    if display_available():
        return
    if os.environ.get("MDM_REQUIRE_DISPLAY") == "1":
        pytest.fail(
            "A display is required (MDM_REQUIRE_DISPLAY=1) but DISPLAY/WAYLAND_DISPLAY is unset."
        )
    pytest.skip("No GTK display available; run under xvfb-run for UI tests.")


@pytest.fixture
def fake_clock():
    """Return an injectable deterministic clock."""
    from fakes import FakeClock

    return FakeClock()


@pytest.fixture
def tmp_database_path(tmp_path: Path) -> Path:
    """Return a temporary database path that does not exist yet."""
    return tmp_path / "mobile-data-monitor" / "mobile-data-monitor.sqlite3"


@pytest.fixture
def repository(tmp_database_path: Path):
    """Return an initialized repository backed by a temporary SQLite database."""
    from mobile_data_monitor.services.repository import initialize_database

    repo = initialize_database(tmp_database_path)
    try:
        yield repo
    finally:
        repo.close()


@pytest.fixture
def require_display() -> None:
    """Require a GTK display, skipping optional tests when none is available."""
    require_display_or_skip()
