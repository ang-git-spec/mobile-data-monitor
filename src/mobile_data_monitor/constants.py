"""Application-wide constants and local storage paths.

All values here are intentionally dependency-free so the domain layer and tests can import
them without touching GTK, D-Bus, or SQLite.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Mapping

APP_ID = "io.github.mobiledatamonitor.MobileDataMonitor"
APP_NAME = "Mobile Data Monitor"
APP_VERSION = "0.1.0"

SCHEMA_VERSION = 2

DATA_DIR_NAME = "mobile-data-monitor"
DATABASE_FILENAME = "mobile-data-monitor.sqlite3"

# Measurement cadence. The one-second tick is display-only and is never persisted.
DISPLAY_TICK_SECONDS = 1
USAGE_SAMPLE_SECONDS = 60
CHECKPOINT_SECONDS = 30
DISPLAY_WINDOW_SAMPLES = 3
EVALUATION_WINDOW_SAMPLES = 60
DISCONTINUITY_SECONDS = 5.0

# Defaults from the specification and data model.
DEFAULT_DROP_THRESHOLD_PERCENT = 50
DEFAULT_DROP_DURATION_SECONDS = 120
DEFAULT_WINDOW_WIDTH = 1024
DEFAULT_WINDOW_HEIGHT = 600

SETTING_DESIGNATED_CONNECTION_ID = "designated_connection_id"
SETTING_DROP_THRESHOLD_PERCENT = "drop_threshold_percent"
SETTING_DROP_DURATION_SECONDS = "drop_duration_seconds"
SETTING_WINDOW_WIDTH = "window_width"
SETTING_WINDOW_HEIGHT = "window_height"
SETTING_SHOW_ALL_INTERFACES = "show_all_interfaces"
SETTING_VOLUME_UNIT = "volume_unit"
SETTING_SPEED_UNIT = "speed_unit"

KNOWN_SETTING_KEYS = frozenset(
    {
        SETTING_DESIGNATED_CONNECTION_ID,
        SETTING_DROP_THRESHOLD_PERCENT,
        SETTING_DROP_DURATION_SECONDS,
        SETTING_WINDOW_WIDTH,
        SETTING_WINDOW_HEIGHT,
        SETTING_SHOW_ALL_INTERFACES,
        SETTING_VOLUME_UNIT,
        SETTING_SPEED_UNIT,
    }
)


def xdg_data_home(env: Mapping[str, str] | None = None) -> Path:
    """Return the XDG data home, falling back to ``~/.local/share``."""
    source = os.environ if env is None else env
    value = source.get("XDG_DATA_HOME")
    if value:
        return Path(value).expanduser()
    return Path.home() / ".local" / "share"


def default_data_dir(env: Mapping[str, str] | None = None) -> Path:
    """Return ``$XDG_DATA_HOME/mobile-data-monitor``."""
    return xdg_data_home(env) / DATA_DIR_NAME


def default_database_path(env: Mapping[str, str] | None = None) -> Path:
    """Return the canonical SQLite database path."""
    return default_data_dir(env) / DATABASE_FILENAME


__all__ = [
    "APP_ID",
    "APP_NAME",
    "APP_VERSION",
    "SCHEMA_VERSION",
    "DATA_DIR_NAME",
    "DATABASE_FILENAME",
    "DISPLAY_TICK_SECONDS",
    "USAGE_SAMPLE_SECONDS",
    "CHECKPOINT_SECONDS",
    "DISPLAY_WINDOW_SAMPLES",
    "EVALUATION_WINDOW_SAMPLES",
    "DISCONTINUITY_SECONDS",
    "DEFAULT_DROP_THRESHOLD_PERCENT",
    "DEFAULT_DROP_DURATION_SECONDS",
    "DEFAULT_WINDOW_WIDTH",
    "DEFAULT_WINDOW_HEIGHT",
    "SETTING_DESIGNATED_CONNECTION_ID",
    "SETTING_DROP_THRESHOLD_PERCENT",
    "SETTING_DROP_DURATION_SECONDS",
    "SETTING_WINDOW_WIDTH",
    "SETTING_WINDOW_HEIGHT",
    "SETTING_SHOW_ALL_INTERFACES",
    "SETTING_VOLUME_UNIT",
    "SETTING_SPEED_UNIT",
    "KNOWN_SETTING_KEYS",
    "xdg_data_home",
    "default_data_dir",
    "default_database_path",
]
