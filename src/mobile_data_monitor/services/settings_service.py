"""Validated access to persisted application settings.

Settings are stored as text key/value rows. This service is the single place that
parses them with domain ranges so an invalid persisted value can never silently
drive the UI or detection logic.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from ..constants import (
    DEFAULT_DROP_DURATION_SECONDS,
    DEFAULT_DROP_THRESHOLD_PERCENT,
    DEFAULT_WINDOW_HEIGHT,
    DEFAULT_WINDOW_WIDTH,
    SETTING_DESIGNATED_CONNECTION_ID,
    SETTING_DROP_DURATION_SECONDS,
    SETTING_DROP_THRESHOLD_PERCENT,
    SETTING_SHOW_ALL_INTERFACES,
    SETTING_SPEED_UNIT,
    SETTING_VOLUME_UNIT,
    SETTING_WINDOW_HEIGHT,
    SETTING_WINDOW_WIDTH,
)
from ..domain.models import Connection
from ..domain.units import (
    DEFAULT_SPEED_UNIT,
    DEFAULT_VOLUME_UNIT,
    normalize_speed_unit,
    normalize_volume_unit,
)
from .repository import Repository


class SettingsValidationError(ValueError):
    """An invalid persisted or requested setting, with the offending key."""

    def __init__(self, key: str, value: object, problem: str) -> None:
        self.key = key
        self.value = value
        self.problem = problem
        super().__init__(f"invalid setting {key}={value!r}: {problem}")


@dataclass(frozen=True)
class ValidatedSettings:
    """Settings after parsing and range validation."""

    designated_connection: Connection | None = None
    drop_threshold_percent: int = DEFAULT_DROP_THRESHOLD_PERCENT
    drop_duration_seconds: int = DEFAULT_DROP_DURATION_SECONDS
    window_width: int = DEFAULT_WINDOW_WIDTH
    window_height: int = DEFAULT_WINDOW_HEIGHT
    show_all_interfaces: bool = False
    volume_unit: str = DEFAULT_VOLUME_UNIT
    speed_unit: str = DEFAULT_SPEED_UNIT
    values: dict[str, str] = field(default_factory=dict)


def _parse_bounded_int(key: str, raw: str, minimum: int, maximum: int | None) -> int:
    try:
        value = int(raw)
    except (TypeError, ValueError) as exc:
        raise SettingsValidationError(key, raw, "must be an integer") from exc
    if value < minimum or (maximum is not None and value > maximum):
        bound = f"{minimum}..{maximum}" if maximum is not None else f">= {minimum}"
        raise SettingsValidationError(key, raw, f"must be {bound}")
    return value


class SettingsService:
    """Read, validate, and write the persisted settings."""

    def __init__(self, repository: Repository) -> None:
        self.repository = repository

    def _raw(self, key: str) -> str | None:
        return self.repository.get_setting_value(key)

    def designated_connection(self) -> Connection | None:
        """Return the designated connection, rejecting a stale identifier."""
        raw = self._raw(SETTING_DESIGNATED_CONNECTION_ID)
        if raw is None:
            return None
        connection_id = _parse_bounded_int(
            SETTING_DESIGNATED_CONNECTION_ID, raw, 1, None
        )
        connection = self.repository.get_connection(connection_id)
        if connection is None:
            raise SettingsValidationError(
                SETTING_DESIGNATED_CONNECTION_ID,
                raw,
                f"connection {connection_id} does not exist",
            )
        return connection

    def validate_all(self) -> ValidatedSettings:
        """Parse every known setting, raising on the first invalid persisted value."""
        raw: dict[str, str] = {}
        values: dict[str, str] = {}
        for key in (
            SETTING_DESIGNATED_CONNECTION_ID,
            SETTING_DROP_THRESHOLD_PERCENT,
            SETTING_DROP_DURATION_SECONDS,
            SETTING_WINDOW_WIDTH,
            SETTING_WINDOW_HEIGHT,
            SETTING_SHOW_ALL_INTERFACES,
            SETTING_VOLUME_UNIT,
            SETTING_SPEED_UNIT,
        ):
            value = self._raw(key)
            if value is not None:
                raw[key] = value

        connection = self.designated_connection()
        threshold = _parse_bounded_int(
            SETTING_DROP_THRESHOLD_PERCENT,
            raw.get(
                SETTING_DROP_THRESHOLD_PERCENT,
                str(DEFAULT_DROP_THRESHOLD_PERCENT),
            ),
            10,
            90,
        )
        duration = _parse_bounded_int(
            SETTING_DROP_DURATION_SECONDS,
            raw.get(
                SETTING_DROP_DURATION_SECONDS, str(DEFAULT_DROP_DURATION_SECONDS)
            ),
            60,
            600,
        )
        width = _parse_bounded_int(
            SETTING_WINDOW_WIDTH,
            raw.get(SETTING_WINDOW_WIDTH, str(DEFAULT_WINDOW_WIDTH)),
            1024,
            None,
        )
        height = _parse_bounded_int(
            SETTING_WINDOW_HEIGHT,
            raw.get(SETTING_WINDOW_HEIGHT, str(DEFAULT_WINDOW_HEIGHT)),
            600,
            None,
        )
        show_all_raw = raw.get(SETTING_SHOW_ALL_INTERFACES, "0")
        if show_all_raw not in {"0", "1"}:
            raise SettingsValidationError(
                SETTING_SHOW_ALL_INTERFACES, show_all_raw, "must be '0' or '1'"
            )
        volume_unit = self._unit(
            SETTING_VOLUME_UNIT,
            raw.get(SETTING_VOLUME_UNIT),
            normalize_volume_unit,
            DEFAULT_VOLUME_UNIT,
        )
        speed_unit = self._unit(
            SETTING_SPEED_UNIT,
            raw.get(SETTING_SPEED_UNIT),
            normalize_speed_unit,
            DEFAULT_SPEED_UNIT,
        )
        values.update(raw)
        return ValidatedSettings(
            designated_connection=connection,
            drop_threshold_percent=threshold,
            drop_duration_seconds=duration,
            window_width=width,
            window_height=height,
            show_all_interfaces=show_all_raw == "1",
            volume_unit=volume_unit,
            speed_unit=speed_unit,
            values=values,
        )

    @staticmethod
    def _unit(key: str, raw: str | None, normalizer, default: str) -> str:
        if raw is None:
            return default
        try:
            return normalizer(raw)
        except ValueError as exc:
            raise SettingsValidationError(key, raw, str(exc)) from exc

    def set_validated(self, key: str, value: object, updated_at_utc: str | None = None):
        """Validate and persist one setting, rejecting values outside its range."""
        if key == SETTING_DESIGNATED_CONNECTION_ID:
            connection_id = _parse_bounded_int(key, str(value), 1, None)
            if self.repository.get_connection(connection_id) is None:
                raise SettingsValidationError(
                    key, value, f"connection {connection_id} does not exist"
                )
            text = str(connection_id)
        elif key == SETTING_DROP_THRESHOLD_PERCENT:
            text = str(_parse_bounded_int(key, str(value), 10, 90))
        elif key == SETTING_DROP_DURATION_SECONDS:
            text = str(_parse_bounded_int(key, str(value), 60, 600))
        elif key == SETTING_WINDOW_WIDTH:
            text = str(_parse_bounded_int(key, str(value), 1024, None))
        elif key == SETTING_WINDOW_HEIGHT:
            text = str(_parse_bounded_int(key, str(value), 600, None))
        elif key == SETTING_SHOW_ALL_INTERFACES:
            text = str(value)
            if text not in {"0", "1"}:
                raise SettingsValidationError(key, value, "must be '0' or '1'")
        elif key == SETTING_VOLUME_UNIT:
            try:
                text = normalize_volume_unit(str(value))
            except ValueError as exc:
                raise SettingsValidationError(key, value, str(exc)) from exc
        elif key == SETTING_SPEED_UNIT:
            try:
                text = normalize_speed_unit(str(value))
            except ValueError as exc:
                raise SettingsValidationError(key, value, str(exc)) from exc
        else:
            raise SettingsValidationError(key, value, "unknown setting")
        return self.repository.set_setting(key, text, updated_at_utc)


__all__ = [
    "SettingsValidationError",
    "ValidatedSettings",
    "SettingsService",
]
