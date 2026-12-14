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
from .repository import Repository
from .traffic_source import CounterSample, TrafficSource, TrafficSourceError


class SessionServiceError(RuntimeError):
    """Base class for session lifecycle errors."""


class SessionAlreadyActive(SessionServiceError):
    """Start was requested while a session was already open."""


class NoActiveSession(SessionServiceError):
    """Stop or tick was requested with no open session."""


class MeasurementUnavailable(SessionServiceError):
    """A session could not start because counters were unreadable."""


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
        sample_interval_seconds: int = USAGE_SAMPLE_SECONDS,
        checkpoint_interval_seconds: int = CHECKPOINT_SECONDS,
    ) -> None:
        self.repository = repository
        self.traffic_source = traffic_source
        self.clock = clock or SystemClock()
        self.notifier = notifier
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
        self._last_down_mbps = 0.0
        self._last_up_mbps = 0.0
        self._last_eval_down_mbps = 0.0
        self._last_eval_up_mbps = 0.0
        self._last_error: str | None = None
        self._last_snapshot = LiveSnapshot()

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
        self._last_down_mbps = 0.0
        self._last_up_mbps = 0.0
        self._last_eval_down_mbps = 0.0
        self._last_eval_up_mbps = 0.0
        self._last_error = None

        self._persist_checkpoint(now_iso, now_boottime)
        return self._snapshot("monitoring")

    def tick(self, now_utc: str | None = None) -> LiveSnapshot:
        """Read counters once and update totals, speeds, samples, and checkpoints."""
        if not self.is_active or self._tracker is None or self._connection is None:
            return self.get_snapshot()

        now_iso = now_utc or self.clock.now_utc_iso()
        now_boottime = self.clock.boottime()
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
        return snapshot

    # -- internals -----------------------------------------------------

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

    def _notify(self, title: str, body: str, kind: str) -> None:
        if self.notifier is None:
            return
        try:
            self.notifier.notify(title, body, kind=kind)
        except Exception:  # pragma: no cover - notifications are best-effort
            self.logger.warning("notification_failed", "local notification failed")


__all__ = [
    "LiveSnapshot",
    "SessionService",
    "SessionServiceError",
    "SessionAlreadyActive",
    "NoActiveSession",
    "MeasurementUnavailable",
]
