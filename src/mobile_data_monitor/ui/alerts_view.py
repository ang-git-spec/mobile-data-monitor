"""Alert rule editor, exceeded-rule indicator, and local alert event list."""

from __future__ import annotations

from typing import Callable

import gi

gi.require_version("Gtk", "4.0")

from gi.repository import Gtk  # noqa: E402

from ..domain.alert_rules import (  # noqa: E402
    ALERT_METRICS,
    ALERT_METRIC_LABELS,
    ALERT_PERIODS,
    ALERT_PERIOD_LABELS,
)
from ..domain.units import (  # noqa: E402
    DEFAULT_VOLUME_UNIT,
    bytes_in_unit,
    format_local_timestamp,
    format_volume,
    normalize_volume_unit,
    unit_to_bytes,
)


class AlertsView(Gtk.Box):
    """Create, edit, enable, disable, and delete usage alert rules."""

    def __init__(
        self,
        repository,
        alert_service=None,
        on_changed=None,
        volume_unit: str = DEFAULT_VOLUME_UNIT,
    ) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=14)
        self.add_css_class("alerts-view")
        self.repository = repository
        self.alert_service = alert_service
        self.on_changed: Callable[[], None] | None = on_changed
        self.volume_unit = normalize_volume_unit(volume_unit)
        self._exceeded_rules: list = []

        heading = Gtk.Label(label="Usage alerts")
        heading.set_xalign(0)
        heading.add_css_class("view-title")
        self.append(heading)

        self.exceeded_label = Gtk.Label(label="")
        self.exceeded_label.set_xalign(0)
        self.exceeded_label.set_wrap(True)
        self.exceeded_label.add_css_class("warning-label")
        self.exceeded_label.set_visible(False)
        self.append(self.exceeded_label)

        editor = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.threshold_label = Gtk.Label(label="Threshold (GB)")
        self.threshold_label.set_xalign(0)
        editor.append(self.threshold_label)
        self.threshold_spin = Gtk.SpinButton.new_with_range(0.01, 100_000, 0.5)
        self.threshold_spin.set_value(5.0)
        editor.append(self.threshold_spin)
        self._configure_threshold_editor()

        period_label = Gtk.Label(label="Period")
        period_label.set_xalign(0)
        editor.append(period_label)
        self.period_dropdown = Gtk.DropDown.new_from_strings(
            [ALERT_PERIOD_LABELS[period] for period in ALERT_PERIODS]
        )
        editor.append(self.period_dropdown)

        metric_label = Gtk.Label(label="Metric")
        metric_label.set_xalign(0)
        editor.append(metric_label)
        self.metric_dropdown = Gtk.DropDown.new_from_strings(
            [ALERT_METRIC_LABELS[metric] for metric in ALERT_METRICS]
        )
        editor.append(self.metric_dropdown)

        enabled_label = Gtk.Label(label="Enabled")
        enabled_label.set_xalign(0)
        editor.append(enabled_label)
        self.enabled_switch = Gtk.Switch()
        self.enabled_switch.set_active(True)
        editor.append(self.enabled_switch)
        self.append(editor)

        # Actions live on their own row so the editor fits the 1024x600 minimum.
        actions = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.add_button = Gtk.Button(label="Add rule")
        self.add_button.add_css_class("suggested-action")
        self.add_button.connect("clicked", lambda _button: self.add_rule())
        actions.append(self.add_button)

        self.edit_button = Gtk.Button(label="Edit rule")
        self.edit_button.set_sensitive(False)
        self.edit_button.connect("clicked", lambda _button: self.edit_selected())
        actions.append(self.edit_button)

        self.update_button = Gtk.Button(label="Save changes")
        self.update_button.set_sensitive(False)
        self.update_button.connect("clicked", lambda _button: self.update_selected())
        actions.append(self.update_button)

        self.toggle_button = Gtk.Button(label="Disable rule")
        self.toggle_button.set_sensitive(False)
        self.toggle_button.connect("clicked", lambda _button: self.toggle_selected())
        actions.append(self.toggle_button)

        self.delete_button = Gtk.Button(label="Delete rule")
        self.delete_button.add_css_class("destructive-action")
        self.delete_button.set_sensitive(False)
        self.delete_button.connect("clicked", lambda _button: self.delete_selected())
        actions.append(self.delete_button)
        self.append(actions)

        self.status_label = Gtk.Label(label="")
        self.status_label.set_xalign(0)
        self.status_label.set_wrap(True)
        self.status_label.add_css_class("status-label")
        self.append(self.status_label)

        rules_heading = Gtk.Label(label="Configured rules")
        rules_heading.set_xalign(0)
        rules_heading.add_css_class("metric-title")
        self.append(rules_heading)
        self.rules_list = Gtk.ListBox()
        self.rules_list.add_css_class("history-list")
        self.rules_list.set_selection_mode(Gtk.SelectionMode.SINGLE)
        self.rules_list.connect("row-selected", self._row_selected)
        self.append(self.rules_list)

        events_heading = Gtk.Label(label="Alert history")
        events_heading.set_xalign(0)
        events_heading.add_css_class("metric-title")
        self.append(events_heading)
        self.events_list = Gtk.ListBox()
        self.events_list.add_css_class("history-list")
        self.events_list.set_selection_mode(Gtk.SelectionMode.NONE)
        self.append(self.events_list)

        self.refresh()

    # -- state ---------------------------------------------------------

    def _format_amount(self, byte_count: int) -> str:
        """Format a volume in the selected unit with a compact precision."""
        decimals = 1 if self.volume_unit == "GB" else 2
        return format_volume(byte_count, self.volume_unit, decimals=decimals)

    def _configure_threshold_editor(self) -> None:
        """Adapt the threshold input range and precision to the active unit."""
        unit = self.volume_unit
        self.threshold_label.set_text(f"Threshold ({unit})")
        # The lower bound stays well below 10 in every unit so thresholds such
        # as 1 or 7 are accepted instead of being clamped to 10.
        if unit == "GB":
            minimum, maximum, step, digits = 0.01, 100_000.0, 0.5, 2
        elif unit == "MB":
            minimum, maximum, step, digits = 0.01, 100_000_000.0, 1.0, 2
        else:
            minimum, maximum, step, digits = 0.01, 100_000_000_000.0, 1.0, 2
        self.threshold_spin.set_range(minimum, maximum)
        self.threshold_spin.set_increments(step, step * 10)
        self.threshold_spin.set_digits(digits)

    def set_volume_unit(self, volume_unit: str) -> None:
        """Change the displayed volume unit and refresh immediately."""
        self.volume_unit = normalize_volume_unit(volume_unit)
        self._configure_threshold_editor()
        self._render_exceeded()
        self.refresh()

    @property
    def selected_rule_id(self) -> int | None:
        """Return the selected rule identifier, if any."""
        row = self.rules_list.get_selected_row()
        return getattr(row, "rule_id", None) if row is not None else None

    def select_rule(self, rule_id: int) -> bool:
        """Select a rule row by identifier."""
        row = self.rules_list.get_row_at_index(0)
        index = 0
        while row is not None:
            if getattr(row, "rule_id", None) == rule_id:
                self.rules_list.select_row(row)
                return True
            index += 1
            row = self.rules_list.get_row_at_index(index)
        return False

    def _row_selected(self, _list_box, row) -> None:
        selected = row is not None
        self.edit_button.set_sensitive(selected)
        self.update_button.set_sensitive(selected)
        self.delete_button.set_sensitive(selected)
        self.toggle_button.set_sensitive(selected)
        if row is None:
            self.toggle_button.set_label("Disable rule")
            return
        rule = next(
            (item for item in self.repository.list_alert_rules() if item.id == row.rule_id),
            None,
        )
        if rule is None:
            self.toggle_button.set_sensitive(False)
            self.toggle_button.set_label("Disable rule")
            return
        self._load_rule_into_editor(rule)
        self._sync_toggle_button(rule)

    def _sync_toggle_button(self, rule) -> None:
        """Match the toggle label to the selected rule's enabled state."""
        self.toggle_button.set_sensitive(True)
        self.toggle_button.set_label(
            "Disable rule" if rule.enabled else "Enable rule"
        )

    def toggle_selected(self) -> bool:
        """Enable or disable the selected rule and persist the change."""
        rule_id = self.selected_rule_id
        if rule_id is None:
            return False
        rule = next(
            (item for item in self.repository.list_alert_rules() if item.id == rule_id),
            None,
        )
        if rule is None:
            return False
        enabled = not bool(rule.enabled)
        if self.alert_service is not None:
            rule = self.alert_service.update_rule(rule, enabled=enabled)
        else:
            from ..services.repository import utc_now_iso

            rule.enabled = 1 if enabled else 0
            rule.updated_at_utc = utc_now_iso()
            self.repository.update_alert_rule(rule)
        self.status_label.set_text(
            f"Rule #{rule.id} {'enabled' if enabled else 'disabled'}."
        )
        self.refresh()
        self._notify_changed()
        return True

    def _load_rule_into_editor(self, rule) -> None:
        self.threshold_spin.set_value(
            bytes_in_unit(rule.threshold_bytes, self.volume_unit)
        )
        self.period_dropdown.set_selected(ALERT_PERIODS.index(rule.period))
        self.metric_dropdown.set_selected(ALERT_METRICS.index(rule.metric))
        self.enabled_switch.set_active(bool(rule.enabled))

    def edit_selected(self) -> bool:
        """Explicitly load the selected rule into the editor and focus it."""
        rule_id = self.selected_rule_id
        if rule_id is None:
            return False
        rule = next(
            (item for item in self.repository.list_alert_rules() if item.id == rule_id),
            None,
        )
        if rule is None:
            return False
        self._load_rule_into_editor(rule)
        self.threshold_spin.grab_focus()
        self.status_label.set_text(f"Editing Rule #{rule.id}.")
        return True

    # -- actions -------------------------------------------------------

    def _editor_values(self) -> tuple[int, str, bool, str]:
        threshold = unit_to_bytes(
            self.threshold_spin.get_value(), self.volume_unit
        )
        period = ALERT_PERIODS[self.period_dropdown.get_selected()]
        metric = ALERT_METRICS[self.metric_dropdown.get_selected()]
        return threshold, period, self.enabled_switch.get_active(), metric

    def add_rule(self):
        """Create a rule from the editor values."""
        threshold, period, enabled, metric = self._editor_values()
        if self.alert_service is not None:
            rule = self.alert_service.create_rule(
                threshold, period, enabled, metric=metric
            )
        else:
            from ..domain.models import AlertRule
            from ..services.repository import utc_now_iso

            now = utc_now_iso()
            rule = self.repository.insert_alert_rule(
                AlertRule(
                    threshold_bytes=threshold,
                    period=period,
                    enabled=1 if enabled else 0,
                    metric=metric,
                    created_at_utc=now,
                    updated_at_utc=now,
                )
            )
        self.status_label.set_text(
            f"Added rule: {self._format_amount(rule.threshold_bytes)} per "
            f"{ALERT_PERIOD_LABELS[rule.period].lower()}."
        )
        self.refresh()
        self._notify_changed()
        return rule

    def update_selected(self):
        """Persist editor values onto the selected rule."""
        rule_id = self.selected_rule_id
        if rule_id is None:
            return None
        threshold, period, enabled, metric = self._editor_values()
        if self.alert_service is not None:
            rule = next(
                (item for item in self.alert_service.list_rules() if item.id == rule_id),
                None,
            )
            if rule is None:
                return None
            rule = self.alert_service.update_rule(
                rule,
                threshold_bytes=threshold,
                period=period,
                enabled=enabled,
                metric=metric,
            )
        else:
            rule = next(
                (item for item in self.repository.list_alert_rules() if item.id == rule_id),
                None,
            )
            if rule is None:
                return None
            from ..services.repository import utc_now_iso

            rule.threshold_bytes = threshold
            rule.period = period
            rule.enabled = 1 if enabled else 0
            rule.metric = metric
            rule.updated_at_utc = utc_now_iso()
            self.repository.update_alert_rule(rule)
        self.status_label.set_text("Rule updated.")
        self.refresh()
        self._notify_changed()
        return rule

    def delete_selected(self) -> bool:
        """Delete the selected rule and its events."""
        rule_id = self.selected_rule_id
        if rule_id is None:
            return False
        if self.alert_service is not None:
            deleted = self.alert_service.delete_rule(rule_id)
        else:
            deleted = self.repository.delete_alert_rule(rule_id)
        self.status_label.set_text("Rule deleted." if deleted else "Rule not found.")
        self.refresh()
        self._notify_changed()
        return deleted

    def set_exceeded(self, rules) -> None:
        """Show the app-closed exceeded indicator without re-notifying."""
        self._exceeded_rules = list(rules)
        self._render_exceeded()

    def _render_exceeded(self) -> None:
        if not self._exceeded_rules:
            self.exceeded_label.set_visible(False)
            self.exceeded_label.set_text("")
            return
        lines = [
            f"• {self._format_amount(rule.threshold_bytes)} "
            f"({ALERT_METRIC_LABELS[rule.metric]}) per "
            f"{ALERT_PERIOD_LABELS[rule.period].lower()} was already exceeded "
            "while the app was closed."
            for rule in self._exceeded_rules
        ]
        self.exceeded_label.set_text("\n".join(lines))
        self.exceeded_label.set_visible(True)

    # -- rendering -----------------------------------------------------

    def refresh(self) -> None:
        """Reload rules and events from the repository, preserving the selection."""
        selected_id = self.selected_rule_id
        self._clear_list(self.rules_list)
        for rule in self.repository.list_alert_rules():
            state = "enabled" if rule.enabled else "disabled"
            text = (
                f"Rule #{rule.id} · "
                f"{self._format_amount(rule.threshold_bytes)} · "
                f"{ALERT_PERIOD_LABELS[rule.period]} · "
                f"{ALERT_METRIC_LABELS[rule.metric]} · {state}"
            )
            if rule.last_notified_period_key:
                text += f" · last alert {rule.last_notified_period_key}"
            row = Gtk.ListBoxRow()
            row.rule_id = rule.id
            label = Gtk.Label(label=text)
            label.set_xalign(0)
            label.set_margin_top(6)
            label.set_margin_bottom(6)
            label.set_margin_start(8)
            label.set_margin_end(8)
            row.set_child(label)
            self.rules_list.append(row)

        self._clear_list(self.events_list)
        events = self.repository.list_alert_events()
        if not events:
            empty = Gtk.ListBoxRow()
            label = Gtk.Label(label="No alerts have fired yet.")
            label.set_xalign(0)
            label.add_css_class("empty-label")
            empty.set_child(label)
            self.events_list.append(empty)
        else:
            rules_by_id = {
                rule.id: rule for rule in self.repository.list_alert_rules()
            }
            for event in reversed(events):
                rule = rules_by_id.get(event.rule_id)
                if rule is not None:
                    attribution = (
                        f"Rule #{event.rule_id} "
                        f"({ALERT_METRIC_LABELS[rule.metric]})"
                    )
                else:
                    # Rule events cascade on deletion, so this is a defensive,
                    # explicit attribution rather than a guessed metric.
                    attribution = f"Rule #{event.rule_id} (deleted)"
                row = Gtk.ListBoxRow()
                label = Gtk.Label(
                    label=(
                        f"{format_local_timestamp(event.fired_at_utc)} · "
                        f"{attribution} · "
                        f"{self._format_amount(event.usage_bytes)} · "
                        f"{event.period_key}"
                    )
                )
                label.set_xalign(0)
                label.set_margin_top(6)
                label.set_margin_bottom(6)
                label.set_margin_start(8)
                label.set_margin_end(8)
                row.set_child(label)
                self.events_list.append(row)

        if selected_id is not None:
            self.select_rule(selected_id)

    @staticmethod
    def _clear_list(list_box: Gtk.ListBox) -> None:
        # Removing a focused row trips GTK's focus-child assertion.
        if list_box.get_focus_child() is not None:
            list_box.set_focus_child(None)
        child = list_box.get_first_child()
        while child is not None:
            next_child = child.get_next_sibling()
            list_box.remove(child)
            child = next_child

    def _notify_changed(self) -> None:
        if self.on_changed is not None:
            self.on_changed()


__all__ = ["AlertsView"]
