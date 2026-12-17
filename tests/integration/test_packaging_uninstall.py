"""Packaging removal rules: only package-owned paths are cleaned (T140)."""

from __future__ import annotations

import re
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
POSTRM = PROJECT_ROOT / "packaging" / "debian" / "postrm"
CONTROL = PROJECT_ROOT / "packaging" / "debian" / "control"
INSTALL = PROJECT_ROOT / "packaging" / "debian" / "install"

ALLOWED_REMOVALS = {
    "/usr/bin/mobile-data-monitor",
    "/usr/share/applications/io.github.mobiledatamonitor.MobileDataMonitor.desktop",
    "/usr/share/icons/hicolor/scalable/apps/io.github.mobiledatamonitor.MobileDataMonitor.svg",
    "/usr/lib/python3/dist-packages/mobile_data_monitor/__pycache__",
}

USER_DATA_PATHS = (
    "$XDG_DATA_HOME/mobile-data-monitor/",
    "~/.local/share/mobile-data-monitor/",
)


def _removal_targets() -> list[str]:
    targets: list[str] = []
    for line in POSTRM.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if stripped.startswith("#") or not stripped.startswith("rm "):
            continue
        targets.extend(stripped.split()[2:])
    return targets


def test_postrm_removes_only_package_owned_paths() -> None:
    targets = _removal_targets()
    assert targets, "postrm should perform explicit cleanup"
    assert set(targets) <= ALLOWED_REMOVALS
    for target in targets:
        assert "mobile-data-monitor" not in target or target.endswith(
            ("mobile-data-monitor", "__pycache__")
        )
        assert ".local/share" not in target
        assert "XDG_DATA_HOME" not in target


def test_postrm_never_deletes_user_data_even_on_purge() -> None:
    text = POSTRM.read_text(encoding="utf-8")
    assert 'if [ "$1" = "purge" ]' in text
    for path in USER_DATA_PATHS:
        assert path in text
    # No removal command may reference the user data directory.
    for line in text.splitlines():
        if line.strip().startswith("rm "):
            assert "mobile-data-monitor.sqlite3" not in line
            assert "XDG_DATA_HOME" not in line
            assert ".local/share/mobile-data-monitor" not in line
    assert re.search(r"preserved", text)


def test_control_declares_required_runtime_dependencies() -> None:
    text = CONTROL.read_text(encoding="utf-8")
    for dependency in (
        "python3",
        "python3-gi",
        "gir1.2-gtk-4.0",
        "network-manager",
        "libsqlite3-0",
    ):
        assert dependency in text
    assert "Architecture: all" in text


def test_install_maps_program_desktop_icon_and_launcher() -> None:
    lines = [
        line.strip()
        for line in INSTALL.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    assert any("src/mobile_data_monitor usr/lib/python3/dist-packages/" in line for line in lines)
    assert any(".desktop usr/share/applications/" in line for line in lines)
    assert any(".svg usr/share/icons/hicolor/scalable/apps/" in line for line in lines)
    assert any("packaging/mobile-data-monitor usr/bin/" in line for line in lines)
