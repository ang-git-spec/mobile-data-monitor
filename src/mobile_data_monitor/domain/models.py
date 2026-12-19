"""Dataclasses mirroring the canonical SQLite schema.

The domain layer is deliberately free of GTK, D-Bus, filesystem, and SQLite imports. Models
validate enumerations and ranges at construction time so invalid states cannot reach the
database even before its CHECK constraints run.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final

VALID_DEVICE_TYPES: Final = frozenset({"wifi", "ethernet", "other"})
VALID_SESSION_STATES: Final = frozenset({"active", "interrupted", "completed", "recovered"})
OPEN_SESSION_STATES: Final = frozenset({"active", "interrupted"})
VALID_GAP_KINDS: Final = frozenset({"recovery", "connection", "suspend", "counter_reset"})
VALID_DIRECTIONS: Final = frozenset({"down", "up"})
VALID_ALERT_PERIODS: Final = frozenset({"session", "day", "week", "month"})
VALID_ALERT_METRICS: Final = frozenset({"total", "download", "upload"})
VALID_DROP_STATUSES: Final = frozenset({"suspected"})


def _require_text(value: object, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field} must be a non-empty string")
    return value


def _optional_text(value: object, field: str) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError(f"{field} must be a string or None")
    return value


def _require_enum(value: object, allowed: frozenset[str], field: str) -> str:
    if value not in allowed:
        raise ValueError(f"{field} must be one of {sorted(allowed)}, got {value!r}")
    return str(value)


def _require_non_negative_int(value: object, field: str) -> int:
    if not isinstance(value, int) or isinstance(value, bool) or value < 0:
        raise ValueError(f"{field} must be a non-negative integer")
    return value


def _require_positive_int(value: object, field: str) -> int:
    if not isinstance(value, int) or isinstance(value, bool) or value <= 0:
        raise ValueError(f"{field} must be a positive integer")
    return value


def _require_non_negative_float(value: object, field: str) -> float:
    if not isinstance(value, (int, float)) or isinstance(value, bool) or value < 0:
        raise ValueError(f"{field} must be a non-negative number")
    return float(value)


def _require_positive_float(value: object, field: str) -> float:
    if not isinstance(value, (int, float)) or isinstance(value, bool) or value <= 0:
        raise ValueError(f"{field} must be a positive number")
    return float(value)


def _optional_link_quality(value: object) -> int | None:
    if value is None:
        return None
    if not isinstance(value, int) or isinstance(value, bool) or not 0 <= value <= 100:
        raise ValueError("link_quality must be an integer from 0 to 100 or None")
    return value


@dataclass
class Connection:
    """A network connection known to the application."""

    identity_key: str
    device_type: str
    display_name: str
    first_seen_at_utc: str
    last_seen_at_utc: str
    created_at_utc: str
    updated_at_utc: str
    nm_uuid: str | None = None
    ssid: str | None = None
    bssid: str | None = None
    interface_name: str | None = None
    id: int | None = None

    def __post_init__(self) -> None:
        self.identity_key = _require_text(self.identity_key, "identity_key")
        self.device_type = _require_enum(self.device_type, VALID_DEVICE_TYPES, "device_type")
        self.display_name = _require_text(self.display_name, "display_name")
        self.first_seen_at_utc = _require_text(self.first_seen_at_utc, "first_seen_at_utc")
        self.last_seen_at_utc = _require_text(self.last_seen_at_utc, "last_seen_at_utc")
        self.created_at_utc = _require_text(self.created_at_utc, "created_at_utc")
        self.updated_at_utc = _require_text(self.updated_at_utc, "updated_at_utc")
        self.nm_uuid = _optional_text(self.nm_uuid, "nm_uuid")
        self.ssid = _optional_text(self.ssid, "ssid")
        self.bssid = _optional_text(self.bssid, "bssid")
        self.interface_name = _optional_text(self.interface_name, "interface_name")


@dataclass
class Session:
    """One user-started monitoring interval."""

    connection_id: int
    started_at_utc: str
    created_at_utc: str
    updated_at_utc: str
    state: str = "active"
    ended_at_utc: str | None = None
    duration_seconds: int = 0
    rx_bytes: int = 0
    tx_bytes: int = 0
    recovery_gap_seconds: int = 0
    id: int | None = None

    def __post_init__(self) -> None:
        self.connection_id = _require_positive_int(self.connection_id, "connection_id")
        self.started_at_utc = _require_text(self.started_at_utc, "started_at_utc")
        self.created_at_utc = _require_text(self.created_at_utc, "created_at_utc")
        self.updated_at_utc = _require_text(self.updated_at_utc, "updated_at_utc")
        self.state = _require_enum(self.state, VALID_SESSION_STATES, "state")
        self.ended_at_utc = _optional_text(self.ended_at_utc, "ended_at_utc")
        self.duration_seconds = _require_non_negative_int(
            self.duration_seconds, "duration_seconds"
        )
        self.rx_bytes = _require_non_negative_int(self.rx_bytes, "rx_bytes")
        self.tx_bytes = _require_non_negative_int(self.tx_bytes, "tx_bytes")
        self.recovery_gap_seconds = _require_non_negative_int(
            self.recovery_gap_seconds, "recovery_gap_seconds"
        )
        if self.state in OPEN_SESSION_STATES and self.ended_at_utc is not None:
            raise ValueError("open sessions must not have an end timestamp")
        if self.state in {"completed", "recovered"} and self.ended_at_utc is None:
            raise ValueError("closed sessions must have an end timestamp")

    @property
    def is_open(self) -> bool:
        """Return True while the session is active or interrupted."""
        return self.state in OPEN_SESSION_STATES

    @property
    def total_bytes(self) -> int:
        """Return downloaded plus uploaded bytes."""
        return self.rx_bytes + self.tx_bytes

    @property
    def session_label(self) -> str:
        """Return the user-facing session identifier."""
        return f"Session #{self.id}"


@dataclass
class SessionGap:
    """A visible interval where measurement was not continuous."""

    session_id: int
    kind: str
    started_at_utc: str
    ended_at_utc: str
    duration_seconds: int
    note: str | None = None
    id: int | None = None

    def __post_init__(self) -> None:
        self.session_id = _require_positive_int(self.session_id, "session_id")
        self.kind = _require_enum(self.kind, VALID_GAP_KINDS, "kind")
        self.started_at_utc = _require_text(self.started_at_utc, "started_at_utc")
        self.ended_at_utc = _require_text(self.ended_at_utc, "ended_at_utc")
        self.duration_seconds = _require_non_negative_int(
            self.duration_seconds, "duration_seconds"
        )
        self.note = _optional_text(self.note, "note")
        if self.ended_at_utc < self.started_at_utc:
            raise ValueError("gap end must not precede gap start")


@dataclass(frozen=True)
class SessionSummary:
    """A compact history row with its monitored connection and child counts."""

    id: int
    connection_id: int
    connection_name: str
    connection_device_type: str
    started_at_utc: str
    ended_at_utc: str | None
    duration_seconds: int
    rx_bytes: int
    tx_bytes: int
    state: str
    gap_count: int = 0
    drop_count: int = 0
    recovery_gap_seconds: int = 0

    @property
    def total_bytes(self) -> int:
        """Return downloaded plus uploaded bytes."""
        return self.rx_bytes + self.tx_bytes

    @property
    def session_label(self) -> str:
        """Return the user-facing session identifier."""
        return f"Session #{self.id}"

    @property
    def is_open(self) -> bool:
        """Return True while the session is active or interrupted."""
        return self.state in OPEN_SESSION_STATES

    @property
    def had_interruption(self) -> bool:
        """Return True when the session recorded a visible measurement gap."""
        return self.gap_count > 0 or self.state in {"interrupted", "recovered"}

    @property
    def interruption_status(self) -> str:
        """Return a short, human-readable interruption status."""
        if self.state == "interrupted":
            return "Interrupted — awaiting recovery"
        if self.state == "recovered":
            return "Recovered after interruption"
        if self.gap_count:
            return f"Interrupted during measurement ({self.gap_count} gap(s))"
        return "Continuous"


@dataclass(frozen=True)
class PeriodSessionRow:
    """One session's values attributed to a selected local period."""

    session_id: int
    connection_id: int
    connection_name: str
    connection_device_type: str
    started_at_utc: str
    ended_at_utc: str | None
    state: str
    rx_bytes: int
    tx_bytes: int
    duration_seconds: int
    recovery_gap_seconds: int = 0
    drop_count: int = 0

    @property
    def total_bytes(self) -> int:
        """Return downloaded plus uploaded bytes inside the period."""
        return self.rx_bytes + self.tx_bytes

    @property
    def is_open(self) -> bool:
        """Return True while the session is active or interrupted."""
        return self.state in OPEN_SESSION_STATES


@dataclass(frozen=True)
class PeriodStatistics:
    """Aggregated statistics for one local day, ISO week, or month."""

    period_key: str
    kind: str
    label: str
    start_at_utc: str
    end_at_utc: str
    rx_bytes: int = 0
    tx_bytes: int = 0
    session_count: int = 0
    duration_seconds: int = 0
    recovery_gap_seconds: int = 0
    drop_count: int = 0
    rows: tuple[PeriodSessionRow, ...] = ()

    @property
    def total_bytes(self) -> int:
        """Return downloaded plus uploaded bytes inside the period."""
        return self.rx_bytes + self.tx_bytes

    @property
    def is_empty(self) -> bool:
        """Return True when no session contributed a sample to the period."""
        return self.session_count == 0


@dataclass(frozen=True)
class SessionDetail:
    """A complete saved session with its connection, gaps, and drop events."""

    session: Session
    connection: Connection
    gaps: tuple[SessionGap, ...] = ()
    drop_events: tuple[SpeedDropEvent, ...] = ()

    @property
    def total_bytes(self) -> int:
        """Return downloaded plus uploaded bytes."""
        return self.session.total_bytes

    @property
    def had_interruption(self) -> bool:
        """Return True when the session recorded a visible measurement gap."""
        return bool(self.gaps) or self.session.state in {"interrupted", "recovered"}

    @property
    def interruption_status(self) -> str:
        """Return a short, human-readable interruption status."""
        if self.session.state == "interrupted":
            return "Interrupted — awaiting recovery"
        if self.session.state == "recovered":
            return "Recovered after interruption"
        if self.gaps:
            return f"Interrupted during measurement ({len(self.gaps)} gap(s))"
        return "Continuous"


@dataclass
class SessionCheckpoint:
    """The single durable recovery point for an open session."""

    session_id: int
    checked_at_utc: str
    duration_seconds: int
    rx_bytes: int
    tx_bytes: int
    connection_available: bool = True
    last_sample_at_utc: str | None = None
    down_mbps_60s: float | None = None
    up_mbps_60s: float | None = None
    link_quality: int | None = None

    def __post_init__(self) -> None:
        self.session_id = _require_positive_int(self.session_id, "session_id")
        self.checked_at_utc = _require_text(self.checked_at_utc, "checked_at_utc")
        self.duration_seconds = _require_non_negative_int(
            self.duration_seconds, "duration_seconds"
        )
        self.rx_bytes = _require_non_negative_int(self.rx_bytes, "rx_bytes")
        self.tx_bytes = _require_non_negative_int(self.tx_bytes, "tx_bytes")
        self.last_sample_at_utc = _optional_text(self.last_sample_at_utc, "last_sample_at_utc")
        if self.down_mbps_60s is not None:
            self.down_mbps_60s = _require_non_negative_float(
                self.down_mbps_60s, "down_mbps_60s"
            )
        if self.up_mbps_60s is not None:
            self.up_mbps_60s = _require_non_negative_float(self.up_mbps_60s, "up_mbps_60s")
        self.link_quality = _optional_link_quality(self.link_quality)


@dataclass
class UsageSample:
    """One persisted 60-second measurement sample."""

    session_id: int
    sampled_at_utc: str
    interval_seconds: int
    rx_bytes_cumulative: int
    tx_bytes_cumulative: int
    rx_delta_bytes: int
    tx_delta_bytes: int
    down_mbps: float
    up_mbps: float
    link_quality: int | None = None
    id: int | None = None

    def __post_init__(self) -> None:
        self.session_id = _require_positive_int(self.session_id, "session_id")
        self.sampled_at_utc = _require_text(self.sampled_at_utc, "sampled_at_utc")
        self.interval_seconds = _require_positive_int(self.interval_seconds, "interval_seconds")
        self.rx_bytes_cumulative = _require_non_negative_int(
            self.rx_bytes_cumulative, "rx_bytes_cumulative"
        )
        self.tx_bytes_cumulative = _require_non_negative_int(
            self.tx_bytes_cumulative, "tx_bytes_cumulative"
        )
        self.rx_delta_bytes = _require_non_negative_int(
            self.rx_delta_bytes, "rx_delta_bytes"
        )
        self.tx_delta_bytes = _require_non_negative_int(
            self.tx_delta_bytes, "tx_delta_bytes"
        )
        self.down_mbps = _require_non_negative_float(self.down_mbps, "down_mbps")
        self.up_mbps = _require_non_negative_float(self.up_mbps, "up_mbps")
        self.link_quality = _optional_link_quality(self.link_quality)


@dataclass
class SpeedBaseline:
    """Typical speed for one connection and direction."""

    connection_id: int
    direction: str
    mbps: float
    observation_seconds: int
    sample_count: int
    established_at_utc: str
    updated_at_utc: str

    def __post_init__(self) -> None:
        self.connection_id = _require_positive_int(self.connection_id, "connection_id")
        self.direction = _require_enum(self.direction, VALID_DIRECTIONS, "direction")
        self.mbps = _require_positive_float(self.mbps, "mbps")
        self.observation_seconds = int(self.observation_seconds)
        if self.observation_seconds < 600:
            raise ValueError("observation_seconds must be at least 600")
        self.sample_count = _require_positive_int(self.sample_count, "sample_count")
        self.established_at_utc = _require_text(self.established_at_utc, "established_at_utc")
        self.updated_at_utc = _require_text(self.updated_at_utc, "updated_at_utc")


@dataclass
class SpeedDropEvent:
    """A suspected sustained speed drop; never recorded as confirmed FUP."""

    session_id: int
    connection_id: int
    direction: str
    started_at_utc: str
    observed_mbps: float
    baseline_mbps: float
    cycle_usage_bytes: int
    created_at_utc: str
    ended_at_utc: str | None = None
    link_quality: int | None = None
    status: str = "suspected"
    notified_at_utc: str | None = None
    id: int | None = None

    def __post_init__(self) -> None:
        self.session_id = _require_positive_int(self.session_id, "session_id")
        self.connection_id = _require_positive_int(self.connection_id, "connection_id")
        self.direction = _require_enum(self.direction, VALID_DIRECTIONS, "direction")
        self.started_at_utc = _require_text(self.started_at_utc, "started_at_utc")
        self.ended_at_utc = _optional_text(self.ended_at_utc, "ended_at_utc")
        self.observed_mbps = _require_non_negative_float(self.observed_mbps, "observed_mbps")
        self.baseline_mbps = _require_positive_float(self.baseline_mbps, "baseline_mbps")
        self.cycle_usage_bytes = _require_non_negative_int(
            self.cycle_usage_bytes, "cycle_usage_bytes"
        )
        self.link_quality = _optional_link_quality(self.link_quality)
        self.status = _require_enum(self.status, VALID_DROP_STATUSES, "status")
        self.notified_at_utc = _optional_text(self.notified_at_utc, "notified_at_utc")
        self.created_at_utc = _require_text(self.created_at_utc, "created_at_utc")


@dataclass
class UsageCycle:
    """Singleton cumulative-usage cycle configuration."""

    anchor_date: str
    updated_at_utc: str
    start_day: int = 1
    reset_at_utc: str | None = None
    id: int = 1

    def __post_init__(self) -> None:
        if self.id != 1:
            raise ValueError("usage_cycles.id must be 1")
        if not isinstance(self.start_day, int) or isinstance(self.start_day, bool):
            raise ValueError("start_day must be an integer from 1 to 31")
        if not 1 <= self.start_day <= 31:
            raise ValueError("start_day must be from 1 to 31")
        self.anchor_date = _require_text(self.anchor_date, "anchor_date")
        self.updated_at_utc = _require_text(self.updated_at_utc, "updated_at_utc")
        self.reset_at_utc = _optional_text(self.reset_at_utc, "reset_at_utc")


@dataclass
class AlertRule:
    """A user-configured usage threshold."""

    threshold_bytes: int
    period: str
    created_at_utc: str
    updated_at_utc: str
    enabled: int = 1
    last_notified_period_key: str | None = None
    id: int | None = None
    metric: str = "total"

    def __post_init__(self) -> None:
        self.threshold_bytes = _require_positive_int(self.threshold_bytes, "threshold_bytes")
        self.period = _require_enum(self.period, VALID_ALERT_PERIODS, "period")
        self.metric = _require_enum(self.metric, VALID_ALERT_METRICS, "metric")
        if self.enabled not in (0, 1):
            raise ValueError("enabled must be 0 or 1")
        self.created_at_utc = _require_text(self.created_at_utc, "created_at_utc")
        self.updated_at_utc = _require_text(self.updated_at_utc, "updated_at_utc")
        self.last_notified_period_key = _optional_text(
            self.last_notified_period_key, "last_notified_period_key"
        )


@dataclass
class AlertEvent:
    """An immutable record that an alert rule fired."""

    rule_id: int
    fired_at_utc: str
    period_key: str
    usage_bytes: int
    id: int | None = None

    def __post_init__(self) -> None:
        self.rule_id = _require_positive_int(self.rule_id, "rule_id")
        self.fired_at_utc = _require_text(self.fired_at_utc, "fired_at_utc")
        self.period_key = _require_text(self.period_key, "period_key")
        self.usage_bytes = _require_non_negative_int(self.usage_bytes, "usage_bytes")


@dataclass
class AppSetting:
    """One key/value preference row."""

    key: str
    value: str
    updated_at_utc: str

    def __post_init__(self) -> None:
        self.key = _require_text(self.key, "key")
        if not isinstance(self.value, str):
            raise ValueError("value must be a string")
        self.updated_at_utc = _require_text(self.updated_at_utc, "updated_at_utc")


__all__ = [
    "VALID_DEVICE_TYPES",
    "VALID_SESSION_STATES",
    "OPEN_SESSION_STATES",
    "VALID_GAP_KINDS",
    "VALID_DIRECTIONS",
    "VALID_ALERT_PERIODS",
    "VALID_ALERT_METRICS",
    "VALID_DROP_STATUSES",
    "Connection",
    "Session",
    "SessionSummary",
    "PeriodSessionRow",
    "PeriodStatistics",
    "SessionDetail",
    "SessionGap",
    "SessionCheckpoint",
    "UsageSample",
    "SpeedBaseline",
    "SpeedDropEvent",
    "UsageCycle",
    "AlertRule",
    "AlertEvent",
    "AppSetting",
]
