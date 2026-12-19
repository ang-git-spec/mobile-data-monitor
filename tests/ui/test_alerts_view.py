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
    assert "2.5 GB · Day · Both / Total · enabled" in row.get_child().get_text()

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


def test_alert_volumes_follow_the_volume_unit(repository, gtk) -> None:
    clock = FakeClock()
    service = AlertService(repository, clock=clock)
    view = _view(repository, service)
    service.create_rule(2_500_000_000, "day")
    service.add_usage(3_000_000_000)
    assert len(service.evaluate()) == 1
    view.refresh()

    assert "2.5 GB" in view.rules_list.get_row_at_index(0).get_child().get_text()
    assert "3.0 GB" in view.events_list.get_row_at_index(0).get_child().get_text()

    view.set_volume_unit("MB")
    assert "2500.00 MB" in view.rules_list.get_row_at_index(0).get_child().get_text()
    assert "3000.00 MB" in view.events_list.get_row_at_index(0).get_child().get_text()

    view.set_volume_unit("KB")
    assert "2500000.00 KB" in view.rules_list.get_row_at_index(0).get_child().get_text()


def test_threshold_editor_and_lists_follow_mb_and_kb_units(repository, gtk) -> None:
    view = _view(repository)
    view.set_volume_unit("MB")
    assert view.threshold_label.get_text() == "Threshold (MB)"
    view.threshold_spin.set_value(500)
    rule = view.add_rule()
    assert rule.threshold_bytes == 500_000_000
    assert "500.00 MB" in view.rules_list.get_row_at_index(0).get_child().get_text()

    view.set_exceeded([rule])
    assert "500.00 MB" in view.exceeded_label.get_text()

    view.set_volume_unit("KB")
    assert view.threshold_label.get_text() == "Threshold (KB)"
    assert "500000.00 KB" in view.rules_list.get_row_at_index(0).get_child().get_text()
    assert "500000.00 KB" in view.exceeded_label.get_text()

    view.select_rule(rule.id)
    assert view.threshold_spin.get_value() == 500_000

    view.set_volume_unit("GB")
    assert view.threshold_label.get_text() == "Threshold (GB)"
    assert view.threshold_spin.get_value() == 0.5


def test_metric_selector_round_trips_through_editor_and_rows(repository, gtk) -> None:
    view = _view(repository)
    view.period_dropdown.set_selected(1)  # day
    view.metric_dropdown.set_selected(2)  # upload
    rule = view.add_rule()
    assert rule.metric == "upload"
    row_text = view.rules_list.get_row_at_index(0).get_child().get_text()
    assert "Upload" in row_text and "Day" in row_text

    view.select_rule(rule.id)
    assert view.metric_dropdown.get_selected() == 2

    view.metric_dropdown.set_selected(1)  # download
    updated = view.update_selected()
    assert updated.metric == "download"
    assert "Download" in view.rules_list.get_row_at_index(0).get_child().get_text()


def test_rule_identifier_and_explicit_edit_action(repository, gtk) -> None:
    view = _view(repository)
    rule = view.add_rule()
    row_text = view.rules_list.get_row_at_index(0).get_child().get_text()
    assert f"Rule #{rule.id}" in row_text

    view.select_rule(rule.id)
    assert view.edit_button.get_sensitive() is True
    view.threshold_spin.set_value(99)
    assert view.edit_selected() is True
    assert view.threshold_spin.get_value() == 5.0
    assert view.status_label.get_text() == f"Editing Rule #{rule.id}."


def test_thresholds_below_ten_are_accepted_in_every_unit(repository, gtk) -> None:
    view = _view(repository)

    view.threshold_spin.set_value(1)
    assert view.threshold_spin.get_value() == 1
    rule = view.add_rule()
    assert rule.threshold_bytes == 1_000_000_000

    view.set_volume_unit("MB")
    view.threshold_spin.set_value(7)
    assert view.threshold_spin.get_value() == 7
    rule = view.add_rule()
    assert rule.threshold_bytes == 7_000_000

    view.set_volume_unit("KB")
    view.threshold_spin.set_value(1)
    assert view.threshold_spin.get_value() == 1
    rule = view.add_rule()
    assert rule.threshold_bytes == 1_000


def test_alert_history_identifies_rules_and_clears_on_delete(repository, gtk) -> None:
    clock = FakeClock()
    service = AlertService(repository, clock=clock)
    view = _view(repository, service)
    rule = service.create_rule(1_000_000_000, "day")
    service.add_usage(1_500_000_000)
    assert len(service.evaluate()) == 1
    view.refresh()

    event_text = view.events_list.get_row_at_index(0).get_child().get_text()
    assert f"Rule #{rule.id}" in event_text
    assert "Both / Total" in event_text

    view.select_rule(rule.id)
    assert view.delete_selected() is True
    # Events cascade with the rule; no stale or broken attribution remains.
    assert repository.list_alert_events() == []
    assert "No alerts have fired yet." in (
        view.events_list.get_row_at_index(0).get_child().get_text()
    )


def test_alert_history_marks_missing_rule_attribution(
    repository, gtk, monkeypatch
) -> None:
    clock = FakeClock()
    service = AlertService(repository, clock=clock)
    view = _view(repository, service)
    rule = service.create_rule(1_000_000_000, "day")
    service.add_usage(1_500_000_000)
    service.evaluate()
    monkeypatch.setattr(repository, "list_alert_rules", lambda: [])
    view.refresh()
    event_text = view.events_list.get_row_at_index(0).get_child().get_text()
    assert f"Rule #{rule.id} (deleted)" in event_text


def test_toggle_button_disables_and_reenables_the_selected_rule(repository, gtk) -> None:
    view = _view(repository)
    assert view.toggle_button.get_sensitive() is False
    assert view.toggle_button.get_label() == "Disable rule"

    rule = view.add_rule()
    view.select_rule(rule.id)
    assert view.toggle_button.get_sensitive() is True
    assert view.toggle_button.get_label() == "Disable rule"

    view.toggle_button.emit("clicked")
    assert repository.get_alert_rule(rule.id).enabled == 0
    assert view.toggle_button.get_label() == "Enable rule"
    assert "disabled" in view.rules_list.get_row_at_index(0).get_child().get_text()
    assert view.status_label.get_text() == f"Rule #{rule.id} disabled."

    view.toggle_button.emit("clicked")
    assert repository.get_alert_rule(rule.id).enabled == 1
    assert view.toggle_button.get_label() == "Disable rule"
    assert "enabled" in view.rules_list.get_row_at_index(0).get_child().get_text()
    assert view.status_label.get_text() == f"Rule #{rule.id} enabled."
