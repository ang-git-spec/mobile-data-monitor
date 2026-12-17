"""Storage-permission verification: 0700 data directory and 0600 database (T131)."""

from __future__ import annotations

import os
import stat

from mobile_data_monitor.services.repository import initialize_database


def _mode(path) -> int:
    return stat.S_IMODE(os.stat(path).st_mode)


def test_data_directory_is_0700_and_database_is_0600(tmp_database_path) -> None:
    repository = initialize_database(tmp_database_path)
    try:
        assert _mode(tmp_database_path.parent) == 0o700
        assert _mode(tmp_database_path) == 0o600
    finally:
        repository.close()


def test_permissions_are_hardened_even_with_a_permissive_umask(
    tmp_database_path,
) -> None:
    previous = os.umask(0o000)
    try:
        repository = initialize_database(tmp_database_path)
        try:
            assert _mode(tmp_database_path.parent) == 0o700
            assert _mode(tmp_database_path) == 0o600
        finally:
            repository.close()
    finally:
        os.umask(previous)
