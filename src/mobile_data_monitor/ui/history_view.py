"""Paginated, virtualized session history with a complete detail panel."""

from __future__ import annotations

from typing import Callable

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gio", "2.0")

from gi.repository import Gio, GObject, Gtk  # noqa: E402

from ..domain.models import SessionDetail, SessionSummary  # noqa: E402
from ..domain.units import format_duration, format_gb, format_local_timestamp  # noqa: E402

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
        return SessionRow

    def do_get_n_items(self) -> int:
        # Gio.ListModel exposes only the materialized pages. ``total_items`` carries the
        # SQL count so the UI can show progress and load the next bounded page.
        return len(self._rows)

    def do_get_item(self, position: int):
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

    def __init__(self, repository, session_service=None) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        self.add_css_class("history-view")
        self.repository = repository
        self.session_service = session_service
        self.current_detail: SessionDetail | None = None
        self.on_changed: Callable[[], None] | None = None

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
        paned = Gtk.Paned(orientation=Gtk.Orientation.HORIZONTAL)
        paned.set_wide_handle(True)
        paned.set_start_child(left)
        paned.set_end_child(self.detail_box)
        paned.set_resize_start_child(True)
        paned.set_resize_end_child(False)
        paned.set_position(620)
        self.append(paned)

        self._refresh_meta()
        self.clear_detail()

    # -- construction --------------------------------------------------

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
        """Reload paging metadata and preserve a clear empty state."""
        self.model.reload()
        self._refresh_meta()
        self.selection.set_selected(Gtk.INVALID_LIST_POSITION)
        self.clear_detail()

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
        )
        dialog.format_secondary_text(
            f"{summary.connection_name} starting "
            f"{format_local_timestamp(summary.started_at_utc)}. "
            "It will be removed from history and all statistics."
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
