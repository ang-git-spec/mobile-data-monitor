"""FUP correlation: cumulative cycle usage, drop evidence, and a labeled estimate."""

from __future__ import annotations

from datetime import datetime, timezone

import gi

gi.require_version("Gtk", "4.0")

from gi.repository import Gtk  # noqa: E402

from ..domain.correlation import correlate_drop_usage  # noqa: E402
from ..domain.units import (  # noqa: E402
    DEFAULT_VOLUME_UNIT,
    format_local_timestamp,
    format_mbps,
    format_utc,
    format_volume,
    normalize_volume_unit,
    resolve_timezone,
)


class CorrelationView(Gtk.Box):
    """Observed drop points against cumulative usage; never a confirmed limit."""

    def __init__(
        self,
        repository,
        session_service=None,
        tz=None,
        now_provider=None,
        volume_unit: str = DEFAULT_VOLUME_UNIT,
    ):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=14)
        self.add_css_class("correlation-view")
        self.repository = repository
        self.session_service = session_service
        self._tz = resolve_timezone(tz)
        self._now_provider = now_provider or (lambda: datetime.now(timezone.utc))
        self.volume_unit = normalize_volume_unit(volume_unit)

        header = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        heading = Gtk.Label(label="FUP correlation")
        heading.set_xalign(0)
        heading.set_hexpand(True)
        heading.add_css_class("view-title")
        header.append(heading)
        self.refresh_button = Gtk.Button(label="Refresh")
        self.refresh_button.connect("clicked", lambda _button: self.refresh())
        header.append(self.refresh_button)
        self.append(header)

        self.cycle_range_label = Gtk.Label(label="")
        self.cycle_range_label.set_xalign(0)
        self.cycle_range_label.set_wrap(True)
        self.cycle_range_label.add_css_class("connection-label")
        self.append(self.cycle_range_label)

        self.cycle_usage_label = Gtk.Label(label="")
        self.cycle_usage_label.set_xalign(0)
        self.cycle_usage_label.add_css_class("metric-value")
        self.append(self.cycle_usage_label)

        self.estimate_label = Gtk.Label(label="")
        self.estimate_label.set_xalign(0)
        self.estimate_label.set_wrap(True)
        self.estimate_label.add_css_class("warning-label")
        self.append(self.estimate_label)

        drops_heading = Gtk.Label(label="Suspected speed drops")
        drops_heading.set_xalign(0)
        drops_heading.add_css_class("metric-title")
        self.append(drops_heading)

        self.empty_label = Gtk.Label(
            label=(
                "No suspected speed drops recorded yet. Sustained drops during "
                "active transfer appear here with the usage at which they occurred."
            )
        )
        self.empty_label.set_xalign(0)
        self.empty_label.set_wrap(True)
        self.empty_label.add_css_class("empty-label")
        self.append(self.empty_label)

        scrolled = Gtk.ScrolledWindow()
        scrolled.set_vexpand(True)
        self.drops_list = Gtk.ListBox()
        self.drops_list.add_css_class("history-list")
        self.drops_list.set_selection_mode(Gtk.SelectionMode.NONE)
        scrolled.set_child(self.drops_list)
        self.append(scrolled)

        self.refresh()

    # -- data ----------------------------------------------------------

    def _now_utc(self) -> str:
        value = self._now_provider()
        if isinstance(value, str):
            return value
        if value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)
        return format_utc(value)

    def refresh(self, now_utc: str | None = None):
        """Reload the cycle, usage, events, and estimate from SQLite."""
        now = now_utc or self._now_utc()
        cycle = self.repository.ensure_usage_cycle(now, self._tz)
        start = self.repository.cycle_start_at_utc(cycle, now, self._tz)
        usage = self.repository.cycle_usage_bytes(cycle, now, self._tz)
        events = self.repository.list_speed_drops()

        range_text = (
            f"Cycle start day {cycle.start_day} · current cycle began "
            f"{format_local_timestamp(start, self._tz)}"
        )
        if cycle.reset_at_utc is not None:
            range_text += (
                f" · counter reset {format_local_timestamp(cycle.reset_at_utc, self._tz)}"
            )
        self.cycle_range_label.set_text(range_text)
        self.cycle_usage_label.set_text(
            "Cumulative usage this cycle: "
            f"{format_volume(usage, self.volume_unit)}"
        )

        estimate = correlate_drop_usage(
            [event.cycle_usage_bytes for event in events],
            volume_unit=self.volume_unit,
        )
        self.estimate_label.set_text(estimate.label)
        if estimate.has_estimate:
            self.estimate_label.add_css_class("estimate-label")
        else:
            self.estimate_label.remove_css_class("estimate-label")

        self._render_drops(events)
        return estimate

    def set_volume_unit(self, volume_unit: str) -> None:
        """Change the displayed volume unit and refresh immediately."""
        self.volume_unit = normalize_volume_unit(volume_unit)
        self.refresh()

    def _render_drops(self, events) -> None:
        self._clear_list()
        self.empty_label.set_visible(not events)
        for event in reversed(events):
            row = Gtk.ListBoxRow()
            direction = "↓" if event.direction == "down" else "↑"
            signal = (
                f"signal {event.link_quality}"
                if event.link_quality is not None
                else "signal unavailable"
            )
            ended = (
                format_local_timestamp(event.ended_at_utc, self._tz)
                if event.ended_at_utc
                else "ongoing"
            )
            label = Gtk.Label(
                label=(
                    f"{format_local_timestamp(event.started_at_utc, self._tz)} · "
                    f"{direction} {format_mbps(event.observed_mbps)} observed vs "
                    f"{format_mbps(event.baseline_mbps)} baseline · {signal} · "
                    f"{format_volume(event.cycle_usage_bytes, self.volume_unit)} "
                    "at drop · "
                    f"{event.status} · {ended}"
                )
            )
            label.set_xalign(0)
            label.set_wrap(True)
            label.set_margin_top(6)
            label.set_margin_bottom(6)
            label.set_margin_start(8)
            label.set_margin_end(8)
            row.set_child(label)
            self.drops_list.append(row)

    def _clear_list(self) -> None:
        child = self.drops_list.get_first_child()
        while child is not None:
            next_child = child.get_next_sibling()
            self.drops_list.remove(child)
            child = next_child


__all__ = ["CorrelationView"]
