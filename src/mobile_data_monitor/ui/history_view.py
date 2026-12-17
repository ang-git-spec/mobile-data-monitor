"""Paginated, virtualized session history with a complete detail panel."""

from __future__ import annotations

from datetime import datetime, timezone as datetime_timezone
from pathlib import Path
from typing import Callable

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gio", "2.0")

from gi.repository import Gio, GLib, GObject, Gtk  # noqa: E402

from ..domain.models import PeriodStatistics, SessionDetail, SessionSummary  # noqa: E402
from ..domain.periods import (  # noqa: E402
    PERIOD_KIND_LABELS,
    PERIOD_KINDS,
    Period,
    current_period,
)
from ..domain.units import (  # noqa: E402
    format_duration,
    format_gb,
    format_local_timestamp,
    format_utc,
    resolve_timezone,
)
from ..services.export_service import ExportCancelled, ExportService  # noqa: E402

PAGE_SIZE = 50


class SessionRow(GObject.Object):
    """GObject wrapper so a ``SessionSummary`` can live in a GTK list model."""

    __gtype_name__ = "MdmSessionRow"

    def __init__(self, summary: SessionSummary) -> None:
        super().__init__()
        self.summary = summary

    @property
    def summary_id(self) -> int:
        return self.summary.id


class PagedSessionModel(GObject.Object, Gio.ListModel):
    """A paged ``Gio.ListModel`` backed by bounded SQL ``LIMIT``/``OFFSET`` queries."""

    __gtype_name__ = "MdmPagedSessionModel"

    def __init__(self, repository, page_size: int = PAGE_SIZE) -> None:
        super().__init__()
        self.repository = repository
        self.page_size = max(1, int(page_size))
        self._rows: list[SessionRow] = []
        self._total = int(repository.count_sessions())
        self._load_next_page()

    def do_get_item_type(self):
        """Return the GObject type stored in this model."""
        return SessionRow

    def do_get_n_items(self) -> int:
        """Return how many rows are currently materialized."""
        # Gio.ListModel exposes only the materialized pages. ``total_items`` carries the
        # SQL count so the UI can show progress and load the next bounded page.
        return len(self._rows)

    def do_get_item(self, position: int):
        """Return the row at ``position``, or None when out of range."""
        if 0 <= position < len(self._rows):
            return self._rows[position]
        return None

    @property
    def total_items(self) -> int:
        """Return the total saved-session count from SQL."""
        return self._total

    @property
    def loaded_items(self) -> int:
        """Return how many rows are currently materialized."""
        return len(self._rows)

    def _load_next_page(self) -> int:
        if len(self._rows) >= self._total:
            return 0
        page = self.repository.list_session_summaries(
            limit=self.page_size, offset=len(self._rows)
        )
        if not page:
            self._total = len(self._rows)
            return 0
        self._rows.extend(SessionRow(summary) for summary in page)
        return len(page)

    def _ensure_loaded(self, position: int) -> None:
        while len(self._rows) <= position and len(self._rows) < self._total:
            if self._load_next_page() == 0:
                break

    def load_more(self) -> int:
        """Materialize the next page and notify list views."""
        before = len(self._rows)
        added = self._load_next_page()
        if added:
            self.items_changed(before, 0, added)
        return added

    def reload(self) -> None:
        """Reset the model from SQL after creation, rename, or deletion."""
        old_loaded = len(self._rows)
        self._rows.clear()
        self._total = int(self.repository.count_sessions())
        self._load_next_page()
        self.items_changed(0, old_loaded, len(self._rows))


class HistoryView(Gtk.Box):
    """Reverse-chronological history list and a detail panel for one session."""

    def __init__(
        self,
        repository,
        session_service=None,
        *,
        timezone=None,
        now_provider: Callable[[], datetime | str] | None = None,
    ) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        self.add_css_class("history-view")
        self.repository = repository
        self.session_service = session_service
        self.current_detail: SessionDetail | None = None
        self.current_stats: PeriodStatistics | None = None
        self.on_changed: Callable[[], None] | None = None
        self._tz = resolve_timezone(timezone)
        self._now_provider = now_provider or (
            lambda: datetime.now(datetime_timezone.utc)
        )
        self._syncing_period_controls = False
        self._export_chooser = None
        self.export_service = ExportService(repository, tz=self._tz)
        self.current_period = current_period(
            "day", self._tz, now=self._now_utc()
        )

        self.statistics_box = self._build_statistics_panel()
        self.append(self.statistics_box)

        header = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.count_label = Gtk.Label(label="0 saved sessions")
        self.count_label.set_xalign(0)
        self.count_label.add_css_class("connection-label")
        self.count_label.set_hexpand(True)
        header.append(self.count_label)

        self.refresh_button = Gtk.Button(label="Refresh")
        self.refresh_button.connect("clicked", lambda _button: self.reload())
        header.append(self.refresh_button)

        self.delete_button = Gtk.Button(label="Delete session")
        self.delete_button.add_css_class("destructive-action")
        self.delete_button.set_sensitive(False)
        self.delete_button.connect("clicked", lambda _button: self._delete_selected())
        header.append(self.delete_button)
        self.append(header)

        self.empty_label = Gtk.Label(label="")
        self.empty_label.set_xalign(0)
        self.empty_label.set_wrap(True)
        self.empty_label.add_css_class("empty-label")
        self.empty_label.set_visible(False)
        self.append(self.empty_label)

        self.model = PagedSessionModel(repository)
        self.model.connect("items-changed", lambda *_args: self._refresh_meta())
        self.selection = Gtk.SingleSelection(model=self.model)
        self.selection.set_autoselect(False)
        self.selection.set_can_unselect(True)
        self.selection.connect("notify::selected", self._selection_changed)

        self.list_view = Gtk.ListView(model=self.selection)
        self.list_view.add_css_class("history-list")
        factory = Gtk.SignalListItemFactory()
        factory.connect("setup", self._setup_row)
        factory.connect("bind", self._bind_row)
        self.list_view.set_factory(factory)

        self.scrolled = Gtk.ScrolledWindow()
        self.scrolled.set_vexpand(True)
        self.scrolled.set_hexpand(True)
        self.scrolled.set_child(self.list_view)
        self.scrolled.get_vadjustment().connect(
            "value-changed", self._maybe_load_more
        )

        left = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        left.append(self.scrolled)
        self.more_button = Gtk.Button(label="Load more sessions")
        self.more_button.connect("clicked", lambda _button: self._load_more())
        left.append(self.more_button)

        self.detail_box = self._build_detail_panel()
        # A scrolled detail panel can shrink below its natural height, avoiding
        # "Trying to measure GtkBox ... but it needs at least ..." warnings while
        # the stack is resized or navigated.
        detail_scroller = Gtk.ScrolledWindow()
        detail_scroller.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        detail_scroller.set_child(self.detail_box)
        paned = Gtk.Paned(orientation=Gtk.Orientation.HORIZONTAL)
        paned.set_wide_handle(True)
        paned.set_start_child(left)
        paned.set_end_child(detail_scroller)
        paned.set_resize_start_child(True)
        paned.set_resize_end_child(False)
        for setter in ("set_shrink_start_child", "set_shrink_end_child"):
            if hasattr(paned, setter):
                getattr(paned, setter)(True)
        paned.set_position(620)
        self.append(paned)

        self._refresh_meta()
        self.clear_detail()
        self.refresh_statistics()
        if self.session_service is not None and hasattr(
            self.session_service, "add_change_listener"
        ):
            self.session_service.add_change_listener(self._on_service_changed)

    # -- construction --------------------------------------------------

    def _build_statistics_panel(self) -> Gtk.Box:
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        box.add_css_class("statistics-panel")

        controls = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        kind_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=0)
        kind_box.add_css_class("linked")
        self.kind_buttons: dict[str, Gtk.ToggleButton] = {}
        for index, kind in enumerate(PERIOD_KINDS):
            button = Gtk.ToggleButton(label=PERIOD_KIND_LABELS[kind])
            if index == 0:
                button.set_active(True)
            else:
                button.set_group(self.kind_buttons[PERIOD_KINDS[0]])
            button.connect("toggled", self._kind_toggled, kind)
            self.kind_buttons[kind] = button
            kind_box.append(button)
        controls.append(kind_box)

        self.previous_button = Gtk.Button(label="Previous")
        self.previous_button.connect("clicked", lambda _button: self.previous_period())
        controls.append(self.previous_button)

        self.period_label = Gtk.Label(label=self.current_period.label)
        self.period_label.set_xalign(0.5)
        self.period_label.set_hexpand(True)
        self.period_label.add_css_class("period-label")
        controls.append(self.period_label)

        self.next_button = Gtk.Button(label="Next")
        self.next_button.connect("clicked", lambda _button: self.next_period())
        controls.append(self.next_button)

        self.today_button = Gtk.Button(label="Today")
        self.today_button.connect("clicked", lambda _button: self.today_period())
        controls.append(self.today_button)
        box.append(controls)

        cards = Gtk.Grid(column_spacing=12, row_spacing=12)
        self.stats_values: dict[str, Gtk.Label] = {}
        card_specs = (
            ("downloaded", "Downloaded", 0, 0),
            ("uploaded", "Uploaded", 1, 0),
            ("total", "Total usage", 2, 0),
            ("sessions", "Sessions", 0, 1),
            ("duration", "Monitored time", 1, 1),
            ("drops", "Suspected drops", 2, 1),
        )
        for key, title, column, row in card_specs:
            card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
            card.add_css_class("metric-card")
            card.add_css_class("stats-card")
            card.set_hexpand(True)
            heading = Gtk.Label(label=title)
            heading.set_xalign(0)
            heading.add_css_class("metric-title")
            value = Gtk.Label(label="0.000 GB")
            value.set_xalign(0)
            value.add_css_class("metric-value")
            value.add_css_class("stats-value")
            card.append(heading)
            card.append(value)
            self.stats_values[key] = value
            cards.attach(card, column, row, 1, 1)
        box.append(cards)

        self.stats_empty_label = Gtk.Label(label="")
        self.stats_empty_label.set_xalign(0)
        self.stats_empty_label.set_wrap(True)
        self.stats_empty_label.add_css_class("empty-label")
        self.stats_empty_label.set_visible(False)
        box.append(self.stats_empty_label)

        export_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.export_period_button = Gtk.Button(
            label="Export period CSV"
        )
        self.export_period_button.connect(
            "clicked", lambda _button: self._choose_export_destination(
                self.current_period
            )
        )
        export_row.append(self.export_period_button)
        self.export_history_button = Gtk.Button(
            label="Export full history CSV"
        )
        self.export_history_button.connect(
            "clicked", lambda _button: self._choose_export_destination(None)
        )
        export_row.append(self.export_history_button)
        self.export_status = Gtk.Label(label="")
        self.export_status.set_xalign(0)
        self.export_status.set_hexpand(True)
        self.export_status.set_wrap(True)
        self.export_status.add_css_class("status-label")
        export_row.append(self.export_status)
        box.append(export_row)
        return box

    @staticmethod
    def _setup_row(_factory, list_item: Gtk.ListItem) -> None:
        box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        box.set_margin_top(6)
        box.set_margin_bottom(6)
        box.set_margin_start(8)
        box.set_margin_end(8)
        for _index in range(5):
            label = Gtk.Label(label="")
            label.set_xalign(0)
            label.set_ellipsize(3)
            box.append(label)
        list_item.set_child(box)

    @staticmethod
    def _bind_row(_factory, list_item: Gtk.ListItem) -> None:
        summary: SessionSummary = list_item.get_item().summary
        box = list_item.get_child()
        values = (
            format_local_timestamp(summary.started_at_utc),
            summary.connection_name,
            format_gb(summary.total_bytes),
            format_duration(summary.duration_seconds),
            summary.interruption_status,
        )
        child = box.get_first_child()
        for value in values:
            if child is None:
                break
            child.set_text(value)
            child = child.get_next_sibling()

    def _build_detail_panel(self) -> Gtk.Box:
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        box.set_margin_start(18)
        box.set_margin_end(8)
        title = Gtk.Label(label="Session details")
        title.set_xalign(0)
        title.add_css_class("view-title")
        box.append(title)

        grid = Gtk.Grid(column_spacing=14, row_spacing=8)
        box.append(grid)
        self.detail_values: dict[str, Gtk.Label] = {}
        rows = (
            ("started", "Started"),
            ("ended", "Ended"),
            ("duration", "Duration"),
            ("downloaded", "Downloaded"),
            ("uploaded", "Uploaded"),
            ("total", "Total"),
            ("connection", "Monitored connection"),
            ("interruption", "Interruption status"),
        )
        for row_index, (key, label_text) in enumerate(rows):
            label = Gtk.Label(label=label_text)
            label.set_xalign(0)
            label.add_css_class("metric-title")
            value = Gtk.Label(label="—")
            value.set_xalign(0)
            value.set_selectable(True)
            value.set_wrap(True)
            self.detail_values[key] = value
            grid.attach(label, 0, row_index, 1, 1)
            grid.attach(value, 1, row_index, 1, 1)

        gaps_heading = Gtk.Label(label="Measurement gaps")
        gaps_heading.set_xalign(0)
        gaps_heading.add_css_class("metric-title")
        box.append(gaps_heading)
        self.gaps_value = Gtk.Label(label="None")
        self.gaps_value.set_xalign(0)
        self.gaps_value.set_wrap(True)
        self.gaps_value.set_selectable(True)
        box.append(self.gaps_value)

        drops_heading = Gtk.Label(label="Suspected speed drops")
        drops_heading.set_xalign(0)
        drops_heading.add_css_class("metric-title")
        box.append(drops_heading)
        self.drops_value = Gtk.Label(label="None")
        self.drops_value.set_xalign(0)
        self.drops_value.set_wrap(True)
        self.drops_value.set_selectable(True)
        box.append(self.drops_value)

        self.detail_empty_label = Gtk.Label(
            label="Select a session to inspect its full details."
        )
        self.detail_empty_label.set_xalign(0)
        self.detail_empty_label.set_wrap(True)
        self.detail_empty_label.add_css_class("empty-label")
        box.append(self.detail_empty_label)
        return box

    # -- public state --------------------------------------------------

    @property
    def selected_summary(self) -> SessionSummary | None:
        """Return the selected history row, if any."""
        item = self.selection.get_selected_item()
        return item.summary if item is not None else None

    def reload(self) -> None:
        """Reload paging metadata and statistics, preserving a clear empty state."""
        # Removing rows while a descendant holds focus trips GTK's focus-child
        # assertion, so detach focus first.
        if self.list_view.get_focus_child() is not None:
            self.list_view.set_focus_child(None)
        self.model.reload()
        self._refresh_meta()
        self.selection.set_selected(Gtk.INVALID_LIST_POSITION)
        self.clear_detail()
        self.refresh_statistics()

    # -- period statistics --------------------------------------------

    def _now_utc(self) -> str:
        value = self._now_provider()
        if isinstance(value, str):
            return value
        if value.tzinfo is None:
            value = value.replace(tzinfo=datetime_timezone.utc)
        return format_utc(value)

    def _kind_toggled(self, button: Gtk.ToggleButton, kind: str) -> None:
        if self._syncing_period_controls or not button.get_active():
            return
        if kind == self.current_period.kind:
            return
        self.select_kind(kind)

    def _sync_period_controls(self) -> None:
        self._syncing_period_controls = True
        try:
            for kind, button in self.kind_buttons.items():
                button.set_active(kind == self.current_period.kind)
            self.period_label.set_text(self.current_period.label)
        finally:
            self._syncing_period_controls = False

    def select_kind(self, kind: str) -> Period:
        """Switch to the current local day, week, or month of ``kind``."""
        self.set_period(current_period(kind, self._tz, now=self._now_utc()))
        return self.current_period

    def set_period(self, period: Period) -> None:
        """Select an explicit period and refresh the statistics cards."""
        self.current_period = period
        self._sync_period_controls()
        self.refresh_statistics()

    def previous_period(self) -> Period:
        """Move to the immediately preceding period."""
        self.set_period(self.current_period.previous())
        return self.current_period

    def next_period(self) -> Period:
        """Move to the immediately following period."""
        self.set_period(self.current_period.next())
        return self.current_period

    def today_period(self) -> Period:
        """Return to the current local period of the selected kind."""
        self.set_period(
            current_period(
                self.current_period.kind, self._tz, now=self._now_utc()
            )
        )
        return self.current_period

    def refresh_statistics(self) -> PeriodStatistics:
        """Recompute and render statistics for the selected period."""
        stats = self.repository.period_statistics(
            self.current_period, now_utc=self._now_utc()
        )
        self.current_stats = stats
        self.period_label.set_text(stats.label)
        self.stats_values["downloaded"].set_text(format_gb(stats.rx_bytes))
        self.stats_values["uploaded"].set_text(format_gb(stats.tx_bytes))
        self.stats_values["total"].set_text(format_gb(stats.total_bytes))
        self.stats_values["sessions"].set_text(str(stats.session_count))
        self.stats_values["duration"].set_text(
            format_duration(stats.duration_seconds)
        )
        self.stats_values["drops"].set_text(str(stats.drop_count))
        self.stats_empty_label.set_text(
            "No usage recorded in this period. Totals are zero; choose another "
            "period or start a measurement."
        )
        self.stats_empty_label.set_visible(stats.is_empty)
        return stats

    def _on_service_changed(self) -> None:
        self.reload()

    # -- CSV export ----------------------------------------------------

    def _choose_export_destination(self, period: Period | None) -> None:
        title = (
            "Export filtered statistics to CSV"
            if period is not None
            else "Export full history to CSV"
        )
        chooser = Gtk.FileChooserNative.new(
            title,
            self.get_root(),
            Gtk.FileChooserAction.SAVE,
            "Export",
            "Cancel",
        )
        chooser.set_modal(True)
        chooser.set_current_name(
            self.export_service.default_filename(self._now_provider())
        )
        chooser.connect("response", self._export_chooser_response, period)
        self._export_chooser = chooser
        chooser.show()

    def _export_chooser_response(self, chooser, response: int, period) -> None:
        self._export_chooser = None
        accepted = response in (Gtk.ResponseType.ACCEPT, Gtk.ResponseType.OK)
        path: str | None = None
        if accepted:
            file = chooser.get_file()
            if file is not None:
                path = file.get_path()
        chooser.destroy()
        if not accepted or not path:
            self.export_status.set_text("Export cancelled.")
            return
        target = Path(path)
        if target.exists():
            self._open_overwrite_dialog(target, period)
        else:
            self._run_export(target, period, overwrite=False)

    def _open_overwrite_dialog(self, target: Path, period: Period | None) -> None:
        dialog = Gtk.MessageDialog(
            transient_for=self.get_root(),
            modal=True,
            message_type=Gtk.MessageType.QUESTION,
            buttons=Gtk.ButtonsType.NONE,
            text="Replace existing file?",
            secondary_text=(
                f"{target} already exists. Replacing it will overwrite the previous "
                "export."
            ),
        )
        dialog.add_button("Cancel", Gtk.ResponseType.CANCEL)
        dialog.add_button("Replace", Gtk.ResponseType.OK)
        dialog.connect("response", self._overwrite_response, target, period)
        dialog.present()

    def _overwrite_response(
        self, dialog: Gtk.MessageDialog, response: int, target: Path, period
    ) -> None:
        dialog.destroy()
        if response == Gtk.ResponseType.OK:
            self._run_export(target, period, overwrite=True)
        else:
            self.export_status.set_text(
                f"Export cancelled: {target} was not overwritten."
            )

    def export_to_path(
        self,
        path: str | Path,
        *,
        period: Period | None = None,
        overwrite: bool = False,
        confirm_overwrite: Callable[[Path], bool] | None = None,
    ):
        """Export to an explicit path; used by the chooser and deterministic tests."""
        target = Path(path)
        if target.exists() and not overwrite:
            confirmed = (
                confirm_overwrite(target) if confirm_overwrite is not None else False
            )
            if not confirmed:
                self.export_status.set_text(
                    f"Export cancelled: {target} already exists."
                )
                return None
            overwrite = True
        return self._run_export(target, period, overwrite=overwrite)

    def _run_export(self, target: Path, period: Period | None, *, overwrite: bool):
        cancelled = {"value": False}
        dialog = None
        cancel_button = None
        if self.get_root() is not None:
            dialog, cancel_button = self._build_progress_dialog(target)
            cancel_button.connect(
                "clicked",
                lambda _button: cancelled.__setitem__("value", True),
            )

        def cancel_requested() -> bool:
            return cancelled["value"]

        def on_progress(count: int) -> bool:
            self.export_status.set_text(
                f"Exporting {count} session(s) to {target}…"
            )
            if dialog is not None:
                context = GLib.MainContext.default()
                while context.pending():
                    context.iteration(False)
            return not cancelled["value"]

        try:
            result = self.export_service.export(
                target,
                period=period,
                overwrite=overwrite,
                progress=on_progress,
                cancel=cancel_requested,
            )
        except ExportCancelled:
            self.export_status.set_text(f"Export cancelled: {target}")
            return None
        except Exception as exc:
            self.export_status.set_text(f"Export failed: {target}: {exc}")
            return None
        finally:
            if dialog is not None:
                dialog.destroy()
        self.export_status.set_text(
            f"Exported {result.row_count} session(s) to {target}"
        )
        return result

    def _build_progress_dialog(self, target: Path):
        window = Gtk.Window(title="Exporting CSV", transient_for=self.get_root())
        window.set_modal(True)
        window.set_default_size(420, -1)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        box.set_margin_top(18)
        box.set_margin_bottom(18)
        box.set_margin_start(18)
        box.set_margin_end(18)
        label = Gtk.Label(label=f"Exporting sessions to {target}")
        label.set_xalign(0)
        label.set_wrap(True)
        box.append(label)
        progress_bar = Gtk.ProgressBar()
        progress_bar.pulse()
        box.append(progress_bar)
        cancel_button = Gtk.Button(label="Cancel export")
        cancel_button.set_halign(Gtk.Align.END)
        box.append(cancel_button)
        window.set_child(box)
        window.present()
        return window, cancel_button

    def show_session(self, session_id: int) -> SessionDetail | None:
        """Load and render one session detail without materializing other rows."""
        detail = self.repository.get_session_detail(session_id)
        if detail is None:
            self.clear_detail()
            return None
        self.current_detail = detail
        session = detail.session
        self.detail_values["started"].set_text(
            format_local_timestamp(session.started_at_utc)
        )
        self.detail_values["ended"].set_text(
            format_local_timestamp(session.ended_at_utc)
            if session.ended_at_utc
            else "Still open"
        )
        self.detail_values["duration"].set_text(
            format_duration(session.duration_seconds)
        )
        self.detail_values["downloaded"].set_text(format_gb(session.rx_bytes))
        self.detail_values["uploaded"].set_text(format_gb(session.tx_bytes))
        self.detail_values["total"].set_text(format_gb(detail.total_bytes))
        self.detail_values["connection"].set_text(detail.connection.display_name)
        self.detail_values["interruption"].set_text(detail.interruption_status)
        self.gaps_value.set_text(self._format_gaps(detail))
        self.drops_value.set_text(self._format_drops(detail))
        self.detail_empty_label.set_visible(False)
        self.delete_button.set_sensitive(True)
        return detail

    def clear_detail(self) -> None:
        """Clear the detail panel and disable destructive actions."""
        self.current_detail = None
        for value in self.detail_values.values():
            value.set_text("—")
        self.gaps_value.set_text("None")
        self.drops_value.set_text("None")
        self.detail_empty_label.set_visible(True)
        self.delete_button.set_sensitive(False)

    def request_delete(
        self,
        session_id: int | None = None,
        confirm_callback: Callable[[SessionSummary], bool] | None = None,
    ) -> bool | None:
        """Delete a session after confirmation; returns None while a dialog is open."""
        summary = self.selected_summary
        if session_id is not None and (
            summary is None or summary.id != session_id
        ):
            detail = self.repository.get_session_detail(session_id)
            if detail is not None:
                session = detail.session
                summary = SessionSummary(
                    id=session.id,
                    connection_id=session.connection_id,
                    connection_name=detail.connection.display_name,
                    connection_device_type=detail.connection.device_type,
                    started_at_utc=session.started_at_utc,
                    ended_at_utc=session.ended_at_utc,
                    duration_seconds=session.duration_seconds,
                    rx_bytes=session.rx_bytes,
                    tx_bytes=session.tx_bytes,
                    state=session.state,
                    gap_count=len(detail.gaps),
                    drop_count=len(detail.drop_events),
                )
        if summary is None:
            return False
        if confirm_callback is not None:
            if not confirm_callback(summary):
                return False
            return self._delete_confirmed(summary.id)
        self._open_delete_dialog(summary)
        return None

    # -- internals -----------------------------------------------------

    def _delete_selected(self) -> None:
        self.request_delete()

    def _open_delete_dialog(self, summary: SessionSummary) -> None:
        dialog = Gtk.MessageDialog(
            transient_for=self.get_root(),
            modal=True,
            message_type=Gtk.MessageType.QUESTION,
            buttons=Gtk.ButtonsType.NONE,
            text="Delete this session?",
            secondary_text=(
                f"{summary.connection_name} starting "
                f"{format_local_timestamp(summary.started_at_utc)}. "
                "It will be removed from history and all statistics."
            ),
        )
        dialog.add_button("Cancel", Gtk.ResponseType.CANCEL)
        dialog.add_button("Delete", Gtk.ResponseType.OK)
        dialog.connect("response", self._delete_response, summary)
        dialog.present()

    def _delete_response(
        self, dialog: Gtk.MessageDialog, response: int, summary: SessionSummary
    ) -> None:
        dialog.destroy()
        if response == Gtk.ResponseType.OK:
            self._delete_confirmed(summary.id)

    def _delete_confirmed(self, session_id: int) -> bool:
        if self.session_service is not None:
            deleted = self.session_service.delete_session(session_id, confirmed=True)
        else:
            deleted = self.repository.delete_session(session_id)
        if deleted:
            self.reload()
            if self.on_changed is not None:
                self.on_changed()
        return deleted

    def _refresh_meta(self) -> None:
        total = self.model.total_items
        loaded = self.model.loaded_items
        self.count_label.set_text(
            f"{total} saved session{'s' if total != 1 else ''}"
        )
        self.empty_label.set_text(
            "No sessions saved yet. Start a measurement on the Dashboard; completed "
            "sessions appear here automatically, newest first."
        )
        self.empty_label.set_visible(total == 0)
        self.list_view.set_visible(total > 0)
        self.more_button.set_visible(loaded < total)
        self.more_button.set_sensitive(loaded < total)
        if total == 0:
            self.selection.set_selected(Gtk.INVALID_LIST_POSITION)

    def _maybe_load_more(self, adjustment: Gtk.Adjustment) -> None:
        if (
            self.model.loaded_items < self.model.total_items
            and adjustment.get_value() + adjustment.get_page_size()
            >= adjustment.get_upper() - 40
        ):
            self._load_more()

    def _load_more(self) -> None:
        if self.model.load_more():
            self._refresh_meta()

    def _selection_changed(self, *_args) -> None:
        summary = self.selected_summary
        if summary is None:
            self.clear_detail()
        else:
            self.show_session(summary.id)

    @staticmethod
    def _format_gaps(detail: SessionDetail) -> str:
        if not detail.gaps:
            return "None — measurement was continuous."
        lines = []
        for gap in detail.gaps:
            lines.append(
                f"{format_local_timestamp(gap.started_at_utc)} → "
                f"{format_local_timestamp(gap.ended_at_utc)} · "
                f"{gap.kind} · {format_duration(gap.duration_seconds)}"
                + (f" · {gap.note}" if gap.note else "")
            )
        return "\n".join(lines)

    @staticmethod
    def _format_drops(detail: SessionDetail) -> str:
        if not detail.drop_events:
            return "None suspected."
        lines = []
        for drop in detail.drop_events:
            lines.append(
                f"{format_local_timestamp(drop.started_at_utc)} · "
                f"{drop.direction} · {drop.observed_mbps:.2f} Mbps observed vs "
                f"{drop.baseline_mbps:.2f} Mbps baseline · {drop.status}"
            )
        return "\n".join(lines)


__all__ = ["PAGE_SIZE", "SessionRow", "PagedSessionModel", "HistoryView"]
