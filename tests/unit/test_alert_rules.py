"""US7 unit tests: alert period keys and threshold evaluation."""

from __future__ import annotations

from zoneinfo import ZoneInfo

import pytest

from mobile_data_monitor.domain.alert_rules import (
    AlertEvaluation,
    alert_period_key,
    alert_period_phrase,
    evaluate_rules,
    format_alert_gb,
    is_threshold_reached,
)
from mobile_data_monitor.domain.models import AlertRule

TZ = ZoneInfo("America/New_York")


def _rule(
    rule_id: int,
    threshold_bytes: int = 5_000_000_000,
    period: str = "day",
    enabled: int = 1,
    last_notified: str | None = None,
) -> AlertRule:
    return AlertRule(
        id=rule_id,
        threshold_bytes=threshold_bytes,
        period=period,
        enabled=enabled,
        last_notified_period_key=last_notified,
        created_at_utc="2026-12-14T16:00:00Z",
        updated_at_utc="2026-12-14T16:00:00Z",
    )


def test_alert_period_keys_use_local_periods_and_iso_weeks() -> None:
    timestamp = "2026-12-14T04:30:00Z"  # Sunday 23:30 local in New York
    assert alert_period_key("day", timestamp, tz=TZ) == "day:2026-12-13"
    assert alert_period_key("day", "2026-12-14T05:00:00Z", tz=TZ) == "day:2026-12-14"
    assert alert_period_key("week", "2026-12-14T05:00:00Z", tz=TZ) == "week:2026-W51"
    assert alert_period_key("month", timestamp, tz=TZ) == "month:2026-12"
    assert alert_period_key("session", timestamp, session_id=42) == "session:42"
    assert alert_period_key("session", timestamp) == "session:none"
    with pytest.raises(ValueError):
        alert_period_key("year", timestamp)


def test_alert_phrases_and_gb_formatting() -> None:
    assert alert_period_phrase("session") == "this session"
    assert alert_period_phrase("day") == "today"
    assert alert_period_phrase("week") == "this week"
    assert alert_period_phrase("month") == "this month"
    with pytest.raises(ValueError):
        alert_period_phrase("year")

    assert format_alert_gb(5_000_000_000) == "5.0 GB"
    assert format_alert_gb(500_000_000) == "0.500 GB"
    assert format_alert_gb(0) == "0.000 GB"

    from mobile_data_monitor.domain.alert_rules import format_alert_amount

    assert format_alert_amount(5_000_000_000, "GB") == "5.0 GB"
    assert format_alert_amount(5_000_000_000, "MB") == "5000.00 MB"
    assert format_alert_amount(5_000_000_000, "KB") == "5000000.00 KB"
    assert format_alert_amount(500_000_000, "MB") == "500.00 MB"
    assert format_alert_amount(500_000, "MB") == "0.500 MB"
    with pytest.raises(ValueError):
        format_alert_amount(1, "TB")


def test_threshold_reached_is_inclusive_and_validated() -> None:
    assert is_threshold_reached(100, 99) is False
    assert is_threshold_reached(100, 100) is True
    assert is_threshold_reached(100, 101) is True
    with pytest.raises(ValueError):
        is_threshold_reached(0, 10)


def test_evaluate_rules_skips_disabled_below_threshold_and_notified() -> None:
    rules = [
        _rule(1, threshold_bytes=1_000, period="day"),
        _rule(2, threshold_bytes=1_000, period="day", enabled=0),
        _rule(3, threshold_bytes=10_000, period="day"),
        _rule(
            4,
            threshold_bytes=1_000,
            period="day",
            last_notified="day:2026-12-14",
        ),
    ]
    usage = {1: 1_500, 2: 50_000, 3: 2_000, 4: 50_000}
    pending = evaluate_rules(
        rules,
        key_for=lambda rule: "day:2026-12-14",
        usage_for=lambda rule, _key: usage[rule.id],
    )
    assert [item.rule_id for item in pending] == [1]
    evaluation = pending[0]
    assert isinstance(evaluation, AlertEvaluation)
    assert evaluation.period_key == "day:2026-12-14"
    assert evaluation.usage_bytes == 1_500
    assert evaluation.threshold_bytes == 1_000
    assert "reached for today" in evaluation.message


def test_evaluate_rules_uses_the_rule_key_for_usage_lookup() -> None:
    rule = _rule(1, threshold_bytes=1_000, period="week")
    seen: list[str] = []

    def usage_for(_rule, key):
        seen.append(key)
        return 2_000

    pending = evaluate_rules(
        [rule], key_for=lambda _rule: "week:2026-W51", usage_for=usage_for
    )
    assert seen == ["week:2026-W51"]
    assert pending[0].rule_id == 1


def test_evaluate_rules_labels_the_estimate_in_the_selected_unit() -> None:
    rule = _rule(1, threshold_bytes=500_000_000, period="day")
    pending = evaluate_rules(
        [rule],
        key_for=lambda _rule: "day:2026-12-14",
        usage_for=lambda _rule, _key: 600_000_000,
        volume_unit="MB",
    )
    assert pending[0].volume_unit == "MB"
    assert "500.00 MB" in pending[0].message
    assert "GB" not in pending[0].message


def test_metric_usage_labels_and_validation() -> None:
    from mobile_data_monitor.domain.alert_rules import (
        ALERT_METRICS,
        alert_metric_label,
        metric_usage,
    )

    assert ALERT_METRICS == ("total", "download", "upload")
    assert metric_usage(100, 40, "total") == 140
    assert metric_usage(100, 40, "download") == 100
    assert metric_usage(100, 40, "upload") == 40
    assert alert_metric_label("total") == "Both / Total"
    assert alert_metric_label("download") == "Download"
    assert alert_metric_label("upload") == "Upload"
    with pytest.raises(ValueError):
        metric_usage(1, 2, "sideways")
    with pytest.raises(ValueError):
        metric_usage(-1, 2, "total")
    with pytest.raises(ValueError):
        alert_metric_label("sideways")


def test_alert_rule_validates_the_metric() -> None:
    from mobile_data_monitor.domain.models import AlertRule

    rule = _rule(1)
    assert rule.metric == "total"
    with pytest.raises(ValueError):
        AlertRule(
            threshold_bytes=1,
            period="day",
            metric="sideways",
            created_at_utc="2026-12-14T16:00:00Z",
            updated_at_utc="2026-12-14T16:00:00Z",
        )


def test_evaluation_message_names_the_selected_metric() -> None:
    rule = _rule(1, threshold_bytes=1_000_000_000, period="day")
    rule.metric = "download"
    pending = evaluate_rules(
        [rule],
        key_for=lambda _rule: "day:2026-12-14",
        usage_for=lambda _rule, _key: 2_000_000_000,
    )
    assert pending[0].metric == "download"
    assert "downloaded" in pending[0].message

    rule.metric = "upload"
    pending = evaluate_rules(
        [rule],
        key_for=lambda _rule: "day:2026-12-14",
        usage_for=lambda _rule, _key: 2_000_000_000,
    )
    assert "uploaded" in pending[0].message


def test_alert_banner_message_includes_rule_metric_usage_threshold_and_period() -> None:
    from mobile_data_monitor.domain.alert_rules import alert_banner_message
    from mobile_data_monitor.domain.models import AlertEvent

    rule = _rule(3, threshold_bytes=1_000_000_000, period="week")
    rule.metric = "upload"
    event = AlertEvent(
        rule_id=3,
        fired_at_utc="2026-12-14T16:00:00Z",
        period_key="week:2026-W51",
        usage_bytes=2_000_000_000,
    )
    assert alert_banner_message(rule, event) == (
        "Rule #3 · Upload · 2.0 GB used vs 1.0 GB threshold · Week (week:2026-W51)"
    )
