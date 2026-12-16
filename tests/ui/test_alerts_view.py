"""US7 UI tests: the alert rule editor, exceeded indicator, and event list."""

from __future__ import annotations

import pytest

from fakes import FakeClock

from mobile_data_monitor.services.alert_service import AlertService

pytestmark = pytest.mark.xvfb

GB = 1_000_000_000


def _view(repository, service=None):
    from mobile_data_monitor.ui.alerts_view import AlertsView

    return AlertsView(repository, service or AlertService(repository, clock=FakeClock()))


def test_alert_editor_creates_updates_and_deletes_rules(repository, gtk) -> None:
    view = _view(repository)
    assert view.rules_list.get_row_at_index(0) is None
    assert "No alerts have fired yet." in view.events_list.get_row_at_index(0).get_child().get_text()

    view.threshold_spin.set_value(2.5)
    view.period_dropdown.set_selected(1)  # day
    rule = view.add_rule()
    assert rule.id is not None
    assert rule.threshold_bytes == 2_500_000_000
    assert rule.period == "day"
    row = view.rules_list.get_row_at_index(0)
    assert row is not None
    assert "2.5 GB · Day · enabled" in row.get_child().get_text()

    view.select_rule(rule.id)
    assert view.selected_rule_id == rule.id
    assert view.threshold_spin.get_value() == 2.5

    view.threshold_spin.set_value(3.0)
    view.period_dropdown.set_selected(2)  # week
    updated = view.update_selected()
    assert updated.period == "week"
    assert updated.threshold_bytes == 3_000_000_000
    assert "Rule updated." == view.status_label.get_text()

    assert view.delete_selected() is True
    assert repository.list_alert_rules() == []
    assert view.status_label.get_text() == "Rule deleted."


def test_alert_view_renders_exceeded_indicator_and_events(repository, gtk) -> None:
    clock = FakeClock()
    service = AlertService(repository, clock=clock)
    view = _view(repository, service)
    rule = service.create_rule(1 * GB, "day")
    service.add_usage(2 * GB)
    events = service.evaluate()
    assert len(events) == 1
    view.refresh()
    event_row = view.events_list.get_row_at_index(0)
    assert "day:2026-12-14" in event_row.get_child().get_text()

    view.set_exceeded([rule])
    assert view.exceeded_label.get_visible() is True
    assert "already exceeded while the app was closed" in view.exceeded_label.get_text()
    view.set_exceeded([])
    assert view.exceeded_label.get_visible() is False
