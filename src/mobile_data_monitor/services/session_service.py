"""Live-session orchestration: start, tick, stop, totals, samples, and checkpoints.

The one-second tick is transient. A 60-second usage sample is persisted for statistics and a
30-second checkpoint is persisted for recovery. The service owns no GTK widgets and can be
driven by a fake clock, fake counter source, and temporary SQLite database in tests.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import timedelta

from ..constants import (
    CHECKPOINT_SECONDS,
    DISCONTINUITY_SECONDS,
    DISPLAY_WINDOW_SAMPLES,
    EVALUATION_WINDOW_SAMPLES,
    USAGE_SAMPLE_SECONDS,
)
from ..domain.measurement import MeasurementTracker, MeasurementUpdate
from ..domain.models import Connection, Session, SessionCheckpoint, SessionGap, UsageSample
from ..domain.units import format_utc, parse_utc
from .clock import Clock, SystemClock
from .logging_utils import get_diagnostic_logger
from .repository import (
    ConnectionConfirmationRequired,
    Repository,
    compute_identity_key,
)
from .traffic_source import CounterSample, TrafficSource, TrafficSourceError


class SessionServiceError(RuntimeError):
    """Base class for session lifecycle errors."""


class ConnectionChangeConfirmationRequired(SessionServiceError):
    """A mid-session connection change needs an explicit user decision."""


class SessionAlreadyActive(SessionServiceError):
    """Start was requested while a session was already open."""


class NoActiveSession(SessionServiceError):
    """Stop or tick was requested with no open session."""


class MeasurementUnavailable(SessionServiceError):
    """A session could not start because counters were unreadable."""


class DeletionNotConfirmed(SessionServiceError):
    """A saved-session deletion was attempted without explicit confirmation."""


@dataclass(frozen=True)
class LiveSnapshot:
    """Immutable view of the live session for the UI."""

    state: str = "idle"
    session_id: int | None = None
    connection_id: int | None = None
    connection_name: str = ""
    started_at_utc: str | None = None
    duration_seconds: int = 0
    rx_bytes: int = 0
    tx_bytes: int = 0
    down_mbps: float = 0.0
    up_mbps: float = 0.0
    eval_down_mbps: float = 0.0
    eval_up_mbps: float = 0.0
    connection_available: bool = True
    counter_reset_count: int = 0
    last_sample_at_utc: str | None = None
    last_error: str | None = None

    @property
    def total_bytes(self) -> int:
        """Return downloaded plus uploaded bytes."""
        return self.rx_bytes + self.tx_bytes

    @property
    def is_monitoring(self) -> bool:
        """Return True while counting is running normally."""
        return self.state == "monitoring"


class SessionService:
    """Own the active session, its tracker, and durable sampling cadence."""

    def __init__(
        self,
        repository: Repository,
        traffic_source: TrafficSource,
        clock: Clock | None = None,
        notifier=None,
        network_manager=None,
        sample_interval_seconds: int = USAGE_SAMPLE_SECONDS,
        checkpoint_interval_seconds: int = CHECKPOINT_SECONDS,
    ) -> None:
        self.repository = repository
        self.traffic_source = traffic_source
        self.clock = clock or SystemClock()
        self.notifier = notifier
        self.network_manager = network_manager
        self.sample_interval_seconds = sample_interval_seconds
        self.checkpoint_interval_seconds = checkpoint_interval_seconds
        self.logger = get_diagnostic_logger()

        self._session: Session | None = None
        self._connection: Connection | None = None
        self._tracker: MeasurementTracker | None = None
        self._started_boottime: float | None = None
        self._last_sample_boottime: float | None = None
        self._last_checkpoint_boottime: float | None = None
        self._last_sample_utc: str | None = None
        self._last_sample_rx = 0
        self._last_sample_tx = 0
        self._connection_available = True
        self._failure_started_utc: str | None = None
        self._failure_started_boottime: float | None = None
        self._failure_reason: str | None = None
        self._connection_blocked = False
        self._pending_connection_change: Connection | None = None
        self._needs_rebase = False
        self._last_down_mbps = 0.0
        self._last_up_mbps = 0.0
        self._last_eval_down_mbps = 0.0
        self._last_eval_up_mbps = 0.0
        self._last_error: str | None = None
        self._last_snapshot = LiveSnapshot()
        self._change_listeners: list[object] = []

    # -- change listeners ----------------------------------------------

    def add_change_listener(self, listener) -> None:
        """Register a callback invoked after stop, recovery, or deletion changes history."""
        if listener not in self._change_listeners:
            self._change_listeners.append(listener)

    def remove_change_listener(self, listener) -> None:
        """Unregister a previously added change listener."""
        if listener in self._change_listeners:
            self._change_listeners.remove(listener)

    def notify_statistics_changed(self) -> None:
        """Notify listeners that saved statistics may have changed.

        Recovery orchestration and other session mutations call this after committing an
        update so the history view refreshes without an application restart.
        """
        for listener in list(self._change_listeners):
            try:
                listener()
            except Exception:  # pragma: no cover - defensive UI boundary
                self.logger.warning(
                    "change_listener_failed", "history change listener failed"
                )

    # -- public state --------------------------------------------------

    @property
    def active_session(self) -> Session | None:
        """Return the in-memory open session, if any."""
        return self._session

    @property
    def is_active(self) -> bool:
        """Return True while a session is open in memory."""
        return self._session is not None and self._session.is_open

    def get_snapshot(self) -> LiveSnapshot:
        """Return the last computed live snapshot without reading counters."""
        return self._last_snapshot

    @property
    def connection_blocked(self) -> bool:
        """Return True while NetworkManager reports the designated hotspot unavailable."""
        return self._connection_blocked

    @property
    def pending_connection_change(self) -> Connection | None:
        """Return the observed replacement connection awaiting user confirmation."""
        return self._pending_connection_change

    # -- NetworkManager reconciliation ---------------------------------

    def on_network_change(self, now_utc: str | None = None) -> LiveSnapshot:
        """Reconcile cached NetworkManager state after a signal or focus refresh."""
        return self.refresh_connection_state(now_utc=now_utc)

    def refresh_connection_state(
        self,
        now_utc: str | None = None,
        now_boottime: float | None = None,
    ) -> LiveSnapshot:
        """Pause, resume, or hold for confirmation based on NetworkManager state."""
        if not self.is_active or self._session is None or self._connection is None:
            return self.get_snapshot()
        if self.network_manager is None:
            return self.get_snapshot()

        now_iso = now_utc or self.clock.now_utc_iso()
        now_boot = self.clock.boottime() if now_boottime is None else now_boottime
        try:
            items = list(self.network_manager.list_connections())
        except Exception as exc:  # defensive boundary around a local D-Bus adapter
            self.logger.warning("network_manager_unavailable", str(exc))
            self._pause_for_connection(
                "network_manager_unavailable", now_iso, now_boot
            )
            return self._snapshot("paused")

        target_key = self._connection.identity_key
        same_identity = [item for item in items if self._identity_of(item) == target_key]
        if same_identity and any(self._is_available(item) for item in same_identity):
            self._pending_connection_change = None
            self._resume_connection(now_iso, now_boot)
            return self._snapshot("monitoring" if not self._connection_blocked else "paused")
        interface = self._connection.interface_name
        replacements = [
            item
            for item in items
            if interface
            and self._interface_of(item) == interface
            and self._is_available(item)
            and self._identity_of(item) != target_key
        ]
        if same_identity:
            if len(replacements) == 1:
                self._pending_connection_change = self._as_connection(replacements[0])
            else:
                self._pending_connection_change = None
            self._pause_for_connection("connection_unavailable", now_iso, now_boot)
            return self._snapshot("paused")

        if len(replacements) == 1 and self._identity_of(replacements[0]) != target_key:
            self._pending_connection_change = self._as_connection(replacements[0])
        else:
            self._pending_connection_change = None
        self._pause_for_connection("connection_unavailable", now_iso, now_boot)
        return self._snapshot("paused")

    def request_connection_change(
        self, connection: Connection, now_utc: str | None = None
    ) -> LiveSnapshot:
        """Request a mid-session change; count only after explicit confirmation."""
        if not self.is_active:
            raise NoActiveSession("no session is active")
        if self._connection is not None and connection.identity_key == self._connection.identity_key:
            return self.get_snapshot()
        self._pending_connection_change = connection
        now_iso = now_utc or self.clock.now_utc_iso()
        self._pause_for_connection("connection_change_pending", now_iso, self.clock.boottime())
        return self._snapshot("paused")

    def confirm_connection_change(
        self, connection: Connection, now_utc: str | None = None
    ) -> LiveSnapshot:
        """Apply a confirmed mid-session connection change without mixing counters."""
        if not self.is_active or self._session is None or self._tracker is None:
            raise NoActiveSession("no session is active")
        if not connection.interface_name:
            raise MeasurementUnavailable("the selected connection has no network interface")

        now_iso = now_utc or self.clock.now_utc_iso()
        now_boot = self.clock.boottime()

        try:
            initial = self.traffic_source.read_counters(connection.interface_name)
        except TrafficSourceError as exc:
            self._record_measurement_failure(exc, now_iso, now_boot)
            raise MeasurementUnavailable(
                f"cannot read traffic counters on {connection.interface_name} ({exc.kind})"
            ) from exc

        if self._failure_started_utc is not None:
            self._close_connection_gap(now_iso, now_boot)
        self._safe_insert_gap(
            SessionGap(
                session_id=self._session.id,
                kind="connection",
                started_at_utc=now_iso,
                ended_at_utc=now_iso,
                duration_seconds=0,
                note=f"connection changed to {connection.display_name} (confirmed)",
            )
        )
        self._tracker.rebase(
            initial.rx_bytes, initial.tx_bytes, initial.read_at_monotonic
        )
        self._connection = connection
        self._session.connection_id = connection.id or self._session.connection_id
        self._session.updated_at_utc = now_iso
        try:
            self.repository.update_session(self._session)
        except sqlite3.Error as exc:
            self._record_disk_error(exc)
        self._pending_connection_change = None
        self._connection_blocked = False
        self._connection_available = True
        self._last_error = None
        self._notify(
            "Monitored connection changed",
            f"Now counting only {connection.display_name}.",
            kind="connection_changed",
        )
        return self._snapshot("monitoring")

    # -- lifecycle -----------------------------------------------------

    def start(
        self, connection: Connection, started_at_utc: str | None = None
    ) -> LiveSnapshot:
        """Start a session for a designated connection and read the initial counters."""
        if self.is_active:
            raise SessionAlreadyActive("a session is already active")
        existing = self.repository.get_open_session()
        if existing is not None:
            raise SessionAlreadyActive(
                "an open session already exists in the database; recover it first"
            )
        if not connection.interface_name:
            raise MeasurementUnavailable(
                "the selected connection has no network interface"
            )
        if self.repository.requires_confirmation(connection.identity_key):
            raise ConnectionConfirmationRequired(
                "this provisional or ambiguous connection identity must be explicitly "
                "confirmed before counting"
            )

        stored_connection = connection
        if connection.id is None:
            stored_connection = self.repository.insert_connection(connection)
        elif self.repository.get_connection(connection.id) is None:
            stored_connection = self.repository.insert_connection(connection)

        try:
            initial = self.traffic_source.read_counters(stored_connection.interface_name)
        except TrafficSourceError as exc:
            raise MeasurementUnavailable(
                f"cannot read traffic counters ({exc.kind})"
            ) from exc

        now_iso = started_at_utc or self.clock.now_utc_iso()
        now_boottime = self.clock.boottime()
        tracker = MeasurementTracker(
            display_window=DISPLAY_WINDOW_SAMPLES,
            evaluation_window=EVALUATION_WINDOW_SAMPLES,
            discontinuity_seconds=DISCONTINUITY_SECONDS,
        )
        tracker.start(initial.rx_bytes, initial.tx_bytes, initial.read_at_monotonic)

        session = Session(
            connection_id=stored_connection.id,
            started_at_utc=now_iso,
            created_at_utc=now_iso,
            updated_at_utc=now_iso,
            state="active",
        )
        session = self.repository.insert_session(session)

        self._session = session
        self._connection = stored_connection
        self._tracker = tracker
        self._started_boottime = now_boottime
        self._last_sample_boottime = now_boottime
        self._last_checkpoint_boottime = now_boottime
        self._last_sample_utc = None
        self._last_sample_rx = 0
        self._last_sample_tx = 0
        self._connection_available = True
        self._failure_started_utc = None
        self._failure_started_boottime = None
        self._failure_reason = None
        self._connection_blocked = False
        self._pending_connection_change = None
        self._needs_rebase = False
        self._last_down_mbps = 0.0
        self._last_up_mbps = 0.0
        self._last_eval_down_mbps = 0.0
        self._last_eval_up_mbps = 0.0
        self._last_error = None

        self._persist_checkpoint(now_iso, now_boottime)
        return self._snapshot("monitoring")

    def resume_session(
        self,
        session: Session,
        connection: Connection,
        checkpoint: SessionCheckpoint | None = None,
        now_utc: str | None = None,
    ) -> LiveSnapshot:
        """Reattach an interrupted session after the user confirms Resume.

        Accumulated totals and duration come from the durable checkpoint, and the
        current counters become a fresh baseline so traffic that occurred while the
        app was down is never attributed to the session.
        """
        if self.is_active:
            raise SessionAlreadyActive("a session is already active")
        if session.state != "interrupted":
            raise SessionServiceError("only an interrupted session can be resumed")
        if not connection.interface_name:
            raise MeasurementUnavailable(
                "the selected connection has no network interface"
            )

        try:
            initial = self.traffic_source.read_counters(connection.interface_name)
        except TrafficSourceError as exc:
            raise MeasurementUnavailable(
                f"cannot read traffic counters ({exc.kind})"
            ) from exc

        now_iso = now_utc or self.clock.now_utc_iso()
        now_boottime = self.clock.boottime()
        base_rx = checkpoint.rx_bytes if checkpoint is not None else session.rx_bytes
        base_tx = checkpoint.tx_bytes if checkpoint is not None else session.tx_bytes
        base_duration = (
            checkpoint.duration_seconds
            if checkpoint is not None
            else session.duration_seconds
        )

        tracker = MeasurementTracker(
            display_window=DISPLAY_WINDOW_SAMPLES,
            evaluation_window=EVALUATION_WINDOW_SAMPLES,
            discontinuity_seconds=DISCONTINUITY_SECONDS,
        )
        tracker.resume(
            initial.rx_bytes,
            initial.tx_bytes,
            initial.read_at_monotonic,
            base_rx,
            base_tx,
        )

        session.state = "active"
        session.duration_seconds = base_duration
        session.rx_bytes = base_rx
        session.tx_bytes = base_tx
        session.updated_at_utc = now_iso
        self.repository.update_session(session)

        self._session = session
        self._connection = connection
        self._tracker = tracker
        # Anchor duration to the restored value, not to process uptime: a reboot
        # resets boottime, so elapsed-since-start would be meaningless.
        self._started_boottime = now_boottime - (
            base_duration + session.recovery_gap_seconds
        )
        self._last_sample_boottime = now_boottime
        self._last_checkpoint_boottime = now_boottime
        self._last_sample_utc = (
            checkpoint.last_sample_at_utc if checkpoint is not None else None
        )
        self._last_sample_rx = base_rx
        self._last_sample_tx = base_tx
        self._connection_available = True
        self._failure_started_utc = None
        self._failure_started_boottime = None
        self._failure_reason = None
        self._connection_blocked = False
        self._pending_connection_change = None
        self._needs_rebase = False
        self._last_down_mbps = 0.0
        self._last_up_mbps = 0.0
        self._last_eval_down_mbps = (
            (checkpoint.down_mbps_60s or 0.0) if checkpoint is not None else 0.0
        )
        self._last_eval_up_mbps = (
            (checkpoint.up_mbps_60s or 0.0) if checkpoint is not None else 0.0
        )
        self._last_error = None

        self._persist_checkpoint(now_iso, now_boottime)
        return self._snapshot("monitoring")

    def tick(self, now_utc: str | None = None) -> LiveSnapshot:
        """Read counters once and update totals, speeds, samples, and checkpoints."""
        if not self.is_active or self._tracker is None or self._connection is None:
            return self.get_snapshot()

        now_iso = now_utc or self.clock.now_utc_iso()
        now_boottime = self.clock.boottime()
        if self.network_manager is not None:
            self.refresh_connection_state(now_iso, now_boottime)
            if self._connection_blocked:
                return self._snapshot("paused")
        interface_name = self._connection.interface_name or ""

        try:
            sample = self.traffic_source.read_counters(interface_name)
        except TrafficSourceError as exc:
            return self._handle_source_failure(exc, now_iso, now_boottime)

        return self._handle_sample(sample, now_iso, now_boottime)

    def stop(self, ended_at_utc: str | None = None) -> LiveSnapshot:
        """Stop the session, persist final values, and delete its recovery checkpoint."""
        if not self.is_active or self._tracker is None or self._session is None:
            raise NoActiveSession("no session is active")

        now_iso = ended_at_utc or self.clock.now_utc_iso()
        now_boottime = self.clock.boottime()
        interface_name = self._connection.interface_name if self._connection else ""

        if self._connection_blocked:
            self._close_connection_gap(now_iso, now_boottime)
        else:
            try:
                final = self.traffic_source.read_counters(interface_name or "")
            except TrafficSourceError as exc:
                self._record_measurement_failure(exc, now_iso, now_boottime)
                self._close_connection_gap(now_iso, now_boottime)
            else:
                if self._failure_started_utc is not None:
                    self._close_connection_gap(now_iso, now_boottime)
                update = self._tracker.update(
                    final.rx_bytes, final.tx_bytes, final.read_at_monotonic
                )
                self._record_gap_for_update(update, now_iso)
                self._apply_update(update)
                self._persist_sample(now_iso, now_boottime, update)

        duration = self._current_duration(now_boottime)
        session = self._session
        session.state = "completed"
        session.ended_at_utc = now_iso
        session.duration_seconds = duration
        session.rx_bytes = self._tracker.rx_bytes_total
        session.tx_bytes = self._tracker.tx_bytes_total
        session.updated_at_utc = now_iso
        try:
            self.repository.update_session(session)
            if session.id is not None:
                self.repository.delete_checkpoint(session.id)
        except sqlite3.Error as exc:
            self._record_disk_error(exc)

        snapshot = self._snapshot("stopped")
        self._session = None
        self._connection = None
        self._tracker = None
        self._started_boottime = None
        self._last_sample_boottime = None
        self._last_checkpoint_boottime = None
        self._failure_started_utc = None
        self._failure_started_boottime = None
        self._failure_reason = None
        self._connection_blocked = False
        self._pending_connection_change = None
        self._needs_rebase = False
        self.notify_statistics_changed()
        return snapshot

    def delete_session(self, session_id: int, confirmed: bool = False) -> bool:
        """Delete one saved session after explicit confirmation.

        Deleting the active session is refused so an in-progress measurement cannot be
        removed from under the live tracker. SQLite cascades to samples, gaps, the
        checkpoint, and drop events, so statistics update immediately.
        """
        if not confirmed:
            raise DeletionNotConfirmed(
                "session deletion requires explicit confirmation"
            )
        if self._session is not None and self._session.id == session_id:
            raise SessionAlreadyActive(
                "stop the active session before deleting it"
            )
        deleted = self.repository.delete_session(session_id)
        if deleted:
            self.notify_statistics_changed()
        return deleted

    # -- internals -----------------------------------------------------

    def _identity_of(self, item) -> str:
        identity = getattr(item, "identity_key", None)
        if identity:
            return str(identity)
        return compute_identity_key(
            nm_uuid=getattr(item, "nm_uuid", None),
            ssid=getattr(item, "ssid", None),
            bssid=getattr(item, "bssid", None),
            device_type=getattr(item, "device_type", "other"),
            display_name=getattr(item, "display_name", None),
            interface_name=getattr(item, "interface_name", None),
        )

    @staticmethod
    def _interface_of(item) -> str | None:
        interface = getattr(item, "interface_name", None)
        return str(interface) if interface else None

    def _is_available(self, item) -> bool:
        checker = getattr(self.network_manager, "is_available", None)
        if callable(checker):
            try:
                identifier = getattr(item, "connection_id", None)
                if identifier is None:
                    identifier = getattr(item, "id", None)
                if identifier is not None:
                    return bool(checker(identifier))
            except Exception:  # pragma: no cover - defensive fake boundary
                pass
        state = getattr(item, "state", "available")
        return state not in {"unavailable", "unknown"}

    def _as_connection(self, item) -> Connection:
        if isinstance(item, Connection):
            return item
        identifier = getattr(item, "connection_id", None)
        if identifier is None:
            identifier = getattr(item, "id", None)
        if identifier is not None:
            stored = self.repository.get_connection(int(identifier))
            if stored is not None:
                return stored
        now_iso = self.clock.now_utc_iso()
        return Connection(
            id=identifier,
            identity_key=self._identity_of(item),
            nm_uuid=getattr(item, "nm_uuid", None),
            ssid=getattr(item, "ssid", None),
            bssid=getattr(item, "bssid", None),
            interface_name=getattr(item, "interface_name", None),
            device_type=getattr(item, "device_type", "other"),
            display_name=getattr(item, "display_name", None) or "Connection",
            first_seen_at_utc=now_iso,
            last_seen_at_utc=now_iso,
            created_at_utc=now_iso,
            updated_at_utc=now_iso,
        )

    def _pause_for_connection(
        self, reason: str, now_iso: str, now_boottime: float
    ) -> None:
        self._connection_available = False
        self._connection_blocked = True
        self._last_error = reason
        if self._failure_started_utc is None:
            self._failure_started_utc = now_iso
            self._failure_started_boottime = now_boottime
            self._failure_reason = reason
            self._notify(
                "Hotspot unavailable",
                "Counting is paused and no other connection will be used.",
                kind="connection_lost",
            )

    def _resume_connection(self, now_iso: str, now_boottime: float) -> None:
        resumed_from_network = False
        if (
            self._failure_started_utc is not None
            and self._failure_reason in {"connection_unavailable", "network_manager_unavailable"}
        ):
            resumed_from_network = True
            self._close_connection_gap(now_iso, now_boottime)
            self._notify(
                "Hotspot reconnected",
                "Counting resumed for the same hotspot.",
                kind="connection_restored",
            )
        if resumed_from_network:
            # Counters may have advanced while unavailable; set a fresh baseline on the
            # next read instead of attributing that interval to the session.
            self._needs_rebase = True
        self._connection_blocked = False
        self._connection_available = True
        self._last_error = None

    def _handle_sample(
        self, sample: CounterSample, now_iso: str, now_boottime: float
    ) -> LiveSnapshot:
        assert self._tracker is not None

        if self._failure_started_utc is not None:
            self._close_connection_gap(now_iso, now_boottime)
            self._notify(
                "Hotspot reconnected",
                "Counting resumed for the same hotspot.",
                kind="connection_restored",
            )

        self._connection_available = True
        self._last_error = None
        if self._needs_rebase:
            self._tracker.rebase(
                sample.rx_bytes, sample.tx_bytes, sample.read_at_monotonic
            )
            self._needs_rebase = False
            return self._snapshot("monitoring")
        update = self._tracker.update(
            sample.rx_bytes, sample.tx_bytes, sample.read_at_monotonic
        )
        self._record_gap_for_update(update, now_iso)
        self._apply_update(update)

        if (
            self._last_sample_boottime is not None
            and now_boottime - self._last_sample_boottime >= self.sample_interval_seconds
        ):
            self._persist_sample(now_iso, now_boottime, update)

        if (
            self._last_checkpoint_boottime is not None
            and now_boottime - self._last_checkpoint_boottime
            >= self.checkpoint_interval_seconds
        ):
            self._persist_checkpoint(now_iso, now_boottime)
            self._persist_open_session(now_iso)

        return self._snapshot("monitoring")

    def _handle_source_failure(
        self, error: TrafficSourceError, now_iso: str, now_boottime: float
    ) -> LiveSnapshot:
        self._record_measurement_failure(error, now_iso, now_boottime)
        return self._snapshot("paused")

    def _record_measurement_failure(
        self, error: TrafficSourceError, now_iso: str, now_boottime: float
    ) -> None:
        first_failure = self._failure_started_utc is None
        if first_failure:
            self._failure_started_utc = now_iso
            self._failure_started_boottime = now_boottime
            self._failure_reason = "traffic_source"
            self._notify(
                "Hotspot unavailable",
                "Counting is paused and no other connection will be used.",
                kind="connection_lost",
            )
        self._connection_available = False
        self._last_error = error.kind
        self.logger.warning(
            "traffic_source_failure", f"counter read failed ({error.kind})"
        )

    def _close_connection_gap(self, now_iso: str, now_boottime: float) -> None:
        if self._failure_started_utc is None or self._failure_started_boottime is None:
            return
        duration = max(0, int(now_boottime - self._failure_started_boottime))
        gap = SessionGap(
            session_id=self._session.id,
            kind="connection",
            started_at_utc=self._failure_started_utc,
            ended_at_utc=now_iso,
            duration_seconds=duration,
            note="connection unavailable",
        )
        self._safe_insert_gap(gap)
        self._failure_started_utc = None
        self._failure_started_boottime = None
        self._failure_reason = None

    def _record_gap_for_update(self, update: MeasurementUpdate, now_iso: str) -> None:
        if update.gap_kind is None or self._session is None:
            return
        if update.gap_kind == "suspend":
            started = format_utc(
                parse_utc(now_iso) - timedelta(seconds=update.elapsed_seconds)
            )
            duration = max(0, int(update.elapsed_seconds))
        else:
            started = now_iso
            duration = 0
        gap = SessionGap(
            session_id=self._session.id,
            kind=update.gap_kind,
            started_at_utc=started,
            ended_at_utc=now_iso,
            duration_seconds=duration,
            note=(
                "counter reset"
                if update.gap_kind == "counter_reset"
                else "sampling discontinuity"
            ),
        )
        self._safe_insert_gap(gap)

    def _apply_update(self, update: MeasurementUpdate) -> None:
        self._last_down_mbps = update.down_mbps
        self._last_up_mbps = update.up_mbps
        self._last_eval_down_mbps = update.eval_down_mbps
        self._last_eval_up_mbps = update.eval_up_mbps

    def _persist_sample(
        self,
        now_iso: str,
        now_boottime: float,
        update: MeasurementUpdate,
    ) -> None:
        if self._tracker is None or self._session is None:
            return
        if self._last_sample_boottime is None:
            return
        interval = int(round(now_boottime - self._last_sample_boottime))
        if interval <= 0:
            return
        rx_delta = max(0, self._tracker.rx_bytes_total - self._last_sample_rx)
        tx_delta = max(0, self._tracker.tx_bytes_total - self._last_sample_tx)
        sample = UsageSample(
            session_id=self._session.id,
            sampled_at_utc=now_iso,
            interval_seconds=interval,
            rx_bytes_cumulative=self._tracker.rx_bytes_total,
            tx_bytes_cumulative=self._tracker.tx_bytes_total,
            rx_delta_bytes=rx_delta,
            tx_delta_bytes=tx_delta,
            down_mbps=update.eval_down_mbps,
            up_mbps=update.eval_up_mbps,
        )
        try:
            self.repository.insert_usage_sample(sample)
        except sqlite3.Error as exc:
            self._record_disk_error(exc)
            return
        self._last_sample_boottime = now_boottime
        self._last_sample_utc = now_iso
        self._last_sample_rx = self._tracker.rx_bytes_total
        self._last_sample_tx = self._tracker.tx_bytes_total

    def _persist_checkpoint(self, now_iso: str, now_boottime: float) -> None:
        if self._tracker is None or self._session is None:
            return
        checkpoint = SessionCheckpoint(
            session_id=self._session.id,
            checked_at_utc=now_iso,
            duration_seconds=self._current_duration(now_boottime),
            rx_bytes=self._tracker.rx_bytes_total,
            tx_bytes=self._tracker.tx_bytes_total,
            last_sample_at_utc=self._last_sample_utc,
            down_mbps_60s=self._last_eval_down_mbps,
            up_mbps_60s=self._last_eval_up_mbps,
            connection_available=self._connection_available,
        )
        try:
            self.repository.upsert_checkpoint(checkpoint)
        except sqlite3.Error as exc:
            self._record_disk_error(exc)
            return
        self._last_checkpoint_boottime = now_boottime

    def _persist_open_session(self, now_iso: str) -> None:
        if self._session is None or self._tracker is None:
            return
        duration = self._current_duration(self.clock.boottime())
        self._session.duration_seconds = duration
        self._session.rx_bytes = self._tracker.rx_bytes_total
        self._session.tx_bytes = self._tracker.tx_bytes_total
        self._session.updated_at_utc = now_iso
        try:
            self.repository.update_session(self._session)
        except sqlite3.Error as exc:
            self._record_disk_error(exc)

    def _current_duration(self, now_boottime: float) -> int:
        if self._started_boottime is None or self._session is None:
            return 0
        elapsed = max(0.0, now_boottime - self._started_boottime)
        return max(0, int(elapsed) - self._session.recovery_gap_seconds)

    def _snapshot(self, state: str) -> LiveSnapshot:
        session = self._session
        tracker = self._tracker
        if session is None or tracker is None:
            return self._last_snapshot
        snapshot = LiveSnapshot(
            state=state,
            session_id=session.id,
            connection_id=session.connection_id,
            connection_name=self._connection.display_name if self._connection else "",
            started_at_utc=session.started_at_utc,
            duration_seconds=self._current_duration(self.clock.boottime()),
            rx_bytes=tracker.rx_bytes_total,
            tx_bytes=tracker.tx_bytes_total,
            down_mbps=self._last_down_mbps if self._connection_available else 0.0,
            up_mbps=self._last_up_mbps if self._connection_available else 0.0,
            eval_down_mbps=self._last_eval_down_mbps,
            eval_up_mbps=self._last_eval_up_mbps,
            connection_available=self._connection_available,
            counter_reset_count=tracker.counter_reset_count,
            last_sample_at_utc=self._last_sample_utc,
            last_error=self._last_error,
        )
        self._last_snapshot = snapshot
        return snapshot

    def _safe_insert_gap(self, gap: SessionGap) -> None:
        try:
            self.repository.insert_gap(gap)
        except sqlite3.Error as exc:
            self._record_disk_error(exc)

    def _record_disk_error(self, error: sqlite3.Error) -> None:
        self._last_error = "disk_write_failed"
        self.logger.error("disk_write_failed", "could not persist session data")
        self._notify(
            "Could not save session data",
            "The session stays open, but local storage is unavailable.",
            kind="disk_write_failed",
        )

    def _notify(self, title: str, body: str, kind: str, **context) -> None:
        if self.notifier is None:
            return
        if self._session is not None:
            context.setdefault("session_id", self._session.id)
        try:
            self.notifier.notify(title, body, kind=kind, **context)
        except TypeError:  # a minimal notifier that accepts no context
            try:
                self.notifier.notify(title, body, kind=kind)
            except Exception:  # pragma: no cover - notifications are best-effort
                self.logger.warning("notification_failed", "local notification failed")
        except Exception:  # pragma: no cover - notifications are best-effort
            self.logger.warning("notification_failed", "local notification failed")


__all__ = [
    "LiveSnapshot",
    "SessionService",
    "SessionServiceError",
    "SessionAlreadyActive",
    "NoActiveSession",
    "MeasurementUnavailable",
    "DeletionNotConfirmed",
    "ConnectionChangeConfirmationRequired",
    "ConnectionConfirmationRequired",
]
