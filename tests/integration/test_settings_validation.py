"""Settings range validation (T149)."""

from __future__ import annotations

import pytest

from fakes import make_connection

from mobile_data_monitor.constants import (
    SETTING_DESIGNATED_CONNECTION_ID,
    SETTING_DROP_DURATION_SECONDS,
    SETTING_DROP_THRESHOLD_PERCENT,
    SETTING_SHOW_ALL_INTERFACES,
    SETTING_SPEED_UNIT,
    SETTING_VOLUME_UNIT,
    SETTING_WINDOW_HEIGHT,
    SETTING_WINDOW_WIDTH,
)
from mobile_data_monitor.services.settings_service import (
    SettingsService,
    SettingsValidationError,
)

TS = "2026-12-14T16:00:00Z"


def test_defaults_are_valid_when_nothing_is_persisted(repository) -> None:
    settings = SettingsService(repository).validate_all()
    assert settings.designated_connection is None
    assert settings.drop_threshold_percent == 50
    assert settings.drop_duration_seconds == 120
    assert settings.window_width == 1024
    assert settings.window_height == 600
    assert settings.show_all_interfaces is False


def test_valid_persisted_values_are_parsed(repository) -> None:
    connection = repository.insert_connection(make_connection(id=None))
    service = SettingsService(repository)
    service.set_validated(SETTING_DESIGNATED_CONNECTION_ID, connection.id, TS)
    service.set_validated(SETTING_DROP_THRESHOLD_PERCENT, 35, TS)
    service.set_validated(SETTING_DROP_DURATION_SECONDS, 180, TS)
    service.set_validated(SETTING_WINDOW_WIDTH, 1280, TS)
    service.set_validated(SETTING_WINDOW_HEIGHT, 720, TS)
    service.set_validated(SETTING_SHOW_ALL_INTERFACES, "1", TS)
    service.set_validated(SETTING_VOLUME_UNIT, "MB", TS)
    service.set_validated(SETTING_SPEED_UNIT, "kbps", TS)

    settings = service.validate_all()
    assert settings.designated_connection.id == connection.id
    assert settings.drop_threshold_percent == 35
    assert settings.drop_duration_seconds == 180
    assert settings.window_width == 1280
    assert settings.window_height == 720
    assert settings.show_all_interfaces is True
    assert settings.volume_unit == "MB"
    assert settings.speed_unit == "Kbps"
    assert repository.get_setting_value(SETTING_SPEED_UNIT) == "Kbps"


@pytest.mark.parametrize(
    ("key", "raw"),
    [
        (SETTING_DESIGNATED_CONNECTION_ID, "999"),
        (SETTING_DESIGNATED_CONNECTION_ID, "not-a-number"),
        (SETTING_DROP_THRESHOLD_PERCENT, "9"),
        (SETTING_DROP_THRESHOLD_PERCENT, "91"),
        (SETTING_DROP_THRESHOLD_PERCENT, "half"),
        (SETTING_DROP_DURATION_SECONDS, "59"),
        (SETTING_DROP_DURATION_SECONDS, "601"),
        (SETTING_WINDOW_WIDTH, "1023"),
        (SETTING_WINDOW_HEIGHT, "599"),
        (SETTING_SHOW_ALL_INTERFACES, "true"),
        (SETTING_VOLUME_UNIT, "TB"),
        (SETTING_SPEED_UNIT, "Gbps"),
    ],
)
def test_invalid_persisted_values_are_rejected_with_the_key(
    repository, key: str, raw: str
) -> None:
    repository.set_setting(key, raw, TS)
    with pytest.raises(SettingsValidationError) as error:
        SettingsService(repository).validate_all()
    assert error.value.key == key
    assert key in str(error.value)


@pytest.mark.parametrize(
    ("key", "value"),
    [
        (SETTING_DESIGNATED_CONNECTION_ID, 42),
        (SETTING_DROP_THRESHOLD_PERCENT, 5),
        (SETTING_DROP_DURATION_SECONDS, 30),
        (SETTING_WINDOW_WIDTH, 800),
        (SETTING_WINDOW_HEIGHT, 480),
        (SETTING_SHOW_ALL_INTERFACES, "yes"),
        (SETTING_VOLUME_UNIT, "TB"),
        (SETTING_SPEED_UNIT, "Gbps"),
        ("unknown_setting", "1"),
    ],
)
def test_invalid_writes_are_rejected_without_persisting(
    repository, key: str, value
) -> None:
    with pytest.raises(SettingsValidationError):
        SettingsService(repository).set_validated(key, value, TS)
    assert repository.get_setting_value(key) is None
