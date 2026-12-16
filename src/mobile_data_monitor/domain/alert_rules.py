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
from .units import bytes_to_gb

ALERT_PERIODS: tuple[str, ...] = ("session", "day", "week", "month")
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


def alert_period_phrase(period: str) -> str:
    """Return the human phrase used in notification bodies."""
    if period not in _ALERT_PERIOD_PHRASES:
        raise ValueError(f"unknown alert period: {period!r}")
    return _ALERT_PERIOD_PHRASES[period]


def format_alert_gb(byte_count: int) -> str:
    """Format an alert amount in decimal GB: one decimal at or above 1 GB."""
    gigabytes = bytes_to_gb(int(byte_count))
    if gigabytes >= 1:
        return f"{gigabytes:.1f} GB"
    return f"{gigabytes:.3f} GB"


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

    @property
    def message(self) -> str:
        """Return the in-app description of the exceeded rule."""
        return (
            f"{format_alert_gb(self.threshold_bytes)} reached for "
            f"{alert_period_phrase(self.period)} ({self.period_key})"
        )


def evaluate_rules(
    rules: Iterable[AlertRule],
    key_for: Callable[[AlertRule], str],
    usage_for: Callable[[AlertRule, str], int],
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
            )
        )
    return pending


__all__ = [
    "ALERT_PERIODS",
    "ALERT_PERIOD_LABELS",
    "AlertEvaluation",
    "alert_period_key",
    "alert_period_phrase",
    "format_alert_gb",
    "is_threshold_reached",
    "evaluate_rules",
]
