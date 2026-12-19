"""Pure alert-rule domain logic: period keys, labels, and threshold evaluation.

Alert periods reuse the local period keys from :mod:`mobile_data_monitor.domain.periods`
(``day:``, ``week:``, ``month:``) and add a session-scoped key. No GTK or SQLite import is
allowed here so evaluation stays deterministic and offline-testable.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, tzinfo
from typing import Callable, Iterable

from .models import AlertRule
from .periods import period_for
from .units import (
    DEFAULT_VOLUME_UNIT,
    bytes_in_unit,
    format_volume,
    normalize_volume_unit,
)

ALERT_PERIODS: tuple[str, ...] = ("session", "day", "week", "month")
ALERT_METRICS: tuple[str, ...] = ("total", "download", "upload")
ALERT_METRIC_LABELS = {
    "total": "Both / Total",
    "download": "Download",
    "upload": "Upload",
}
_METRIC_PHRASES = {"total": "", "download": " downloaded", "upload": " uploaded"}
ALERT_PERIOD_LABELS = {
    "session": "Session",
    "day": "Day",
    "week": "Week",
    "month": "Month",
}
_ALERT_PERIOD_PHRASES = {
    "session": "this session",
    "day": "today",
    "week": "this week",
    "month": "this month",
}


def alert_period_key(
    period: str,
    timestamp: str | datetime,
    session_id: int | None = None,
    tz: tzinfo | None = None,
) -> str:
    """Return the stable period key used by alert rules and events."""
    if period == "session":
        if session_id is None:
            return "session:none"
        return f"session:{int(session_id)}"
    return period_for(timestamp, period, tz).key


def validate_alert_metric(metric: str) -> str:
    """Return a supported alert metric name."""
    if metric not in ALERT_METRICS:
        raise ValueError(f"metric must be one of {ALERT_METRICS}, got {metric!r}")
    return metric


def alert_metric_label(metric: str) -> str:
    """Return the human-readable label for an alert metric."""
    return ALERT_METRIC_LABELS[validate_alert_metric(metric)]


def metric_usage(downloaded_bytes: int, uploaded_bytes: int, metric: str) -> int:
    """Return the usage selected by an alert metric."""
    selected = validate_alert_metric(metric)
    if downloaded_bytes < 0 or uploaded_bytes < 0:
        raise ValueError("usage values must be non-negative")
    if selected == "download":
        return int(downloaded_bytes)
    if selected == "upload":
        return int(uploaded_bytes)
    return int(downloaded_bytes) + int(uploaded_bytes)


def alert_period_phrase(period: str) -> str:
    """Return the human phrase used in notification bodies."""
    if period not in _ALERT_PERIOD_PHRASES:
        raise ValueError(f"unknown alert period: {period!r}")
    return _ALERT_PERIOD_PHRASES[period]


def format_alert_amount(
    byte_count: int, volume_unit: str = DEFAULT_VOLUME_UNIT
) -> str:
    """Format an alert amount in the selected unit with compact precision."""
    unit = normalize_volume_unit(volume_unit)
    value = bytes_in_unit(int(byte_count), unit)
    if value < 1:
        decimals = 3
    else:
        decimals = 1 if unit == "GB" else 2
    return format_volume(int(byte_count), unit, decimals=decimals)


def format_alert_gb(byte_count: int) -> str:
    """Format an alert amount in decimal GB (backward-compatible helper)."""
    return format_alert_amount(byte_count, "GB")


def is_threshold_reached(threshold_bytes: int, usage_bytes: int) -> bool:
    """Return True when usage reached or crossed a threshold."""
    if threshold_bytes <= 0:
        raise ValueError("threshold_bytes must be positive")
    return int(usage_bytes) >= int(threshold_bytes)


@dataclass(frozen=True)
class AlertEvaluation:
    """One enabled rule whose threshold is reached in a not-yet-notified period."""

    rule_id: int
    period: str
    period_key: str
    threshold_bytes: int
    usage_bytes: int
    volume_unit: str = DEFAULT_VOLUME_UNIT
    metric: str = "total"

    @property
    def message(self) -> str:
        """Return the in-app description of the exceeded rule."""
        return (
            f"{format_alert_amount(self.threshold_bytes, self.volume_unit)}"
            f"{_METRIC_PHRASES[self.metric]} reached for "
            f"{alert_period_phrase(self.period)} ({self.period_key})"
        )


def alert_banner_message(rule: AlertRule, event) -> str:
    """Return a prominent one-line description of a fired alert."""
    return (
        f"Rule #{rule.id} · {ALERT_METRIC_LABELS[rule.metric]} · "
        f"{format_alert_amount(event.usage_bytes)} used vs "
        f"{format_alert_amount(rule.threshold_bytes)} threshold · "
        f"{ALERT_PERIOD_LABELS[rule.period]} ({event.period_key})"
    )


def evaluate_rules(
    rules: Iterable[AlertRule],
    key_for: Callable[[AlertRule], str],
    usage_for: Callable[[AlertRule, str], int],
    volume_unit: str = DEFAULT_VOLUME_UNIT,
) -> list[AlertEvaluation]:
    """Return enabled rules that reached their threshold in an unnotified period."""
    pending: list[AlertEvaluation] = []
    for rule in rules:
        if not rule.enabled:
            continue
        key = key_for(rule)
        if rule.last_notified_period_key == key:
            continue
        usage = usage_for(rule, key)
        if not is_threshold_reached(rule.threshold_bytes, usage):
            continue
        pending.append(
            AlertEvaluation(
                rule_id=int(rule.id),
                period=rule.period,
                period_key=key,
                threshold_bytes=rule.threshold_bytes,
                usage_bytes=usage,
                volume_unit=normalize_volume_unit(volume_unit),
                metric=rule.metric,
            )
        )
    return pending


__all__ = [
    "ALERT_PERIODS",
    "ALERT_METRICS",
    "ALERT_PERIOD_LABELS",
    "ALERT_METRIC_LABELS",
    "AlertEvaluation",
    "alert_period_key",
    "alert_period_phrase",
    "validate_alert_metric",
    "alert_metric_label",
    "metric_usage",
    "alert_banner_message",
    "format_alert_amount",
    "format_alert_gb",
    "is_threshold_reached",
    "evaluate_rules",
]
