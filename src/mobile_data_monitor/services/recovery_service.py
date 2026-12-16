"""Interrupted-session detection, Resume, and Finalize flows.

A session left open by a crash, reboot, or forced exit is detected at startup. Detection
marks an ``active`` row ``interrupted``; the user then either resumes the same measurement
(with the downtime recorded as a visible recovery gap and counters re-baselined) or finalizes
it at the last durable checkpoint and marks it ``recovered``.

The service is GTK-free and deterministic under an injected clock and database.
"""

from __future__ import annotations

from dataclasses import dataclass

from ..domain.models import Connection, Session, SessionCheckpoint, SessionGap
from ..domain.units import parse_utc
from .clock import Clock, SystemClock
from .logging_utils import get_diagnostic_logger
from .repository import Repository
from .session_service import LiveSnapshot, SessionService, SessionServiceError


class RecoveryError(RuntimeError):
    """Base class for recovery failures."""


class NoInterruptedSession(RecoveryError):
    """Raised when recovery is requested with no unfinished session."""


class RecoveryResumeUnavailable(RecoveryError):
    """Raised when a session cannot be resumed without a live session service."""


def recovery_gap_seconds(anchor_utc: str, now_utc: str) -> int:
    """Return the non-negative whole seconds between a checkpoint anchor and now."""
    elapsed = (parse_utc(now_utc) - parse_utc(anchor_utc)).total_seconds()
    return max(0, int(elapsed))


@dataclass(frozen=True)
class RecoveryCandidate:
    """An unfinished session awaiting a Resume or Finalize decision."""

    session: Session
    connection: Connection
    checkpoint: SessionCheckpoint | None = None
    anchor_at_utc: str = ""
    detected_at_utc: str = ""

    @property
    def session_id(self) -> int:
        """Return the unfinished session identifier."""
        return int(self.session.id)

    @property
    def checkpoint_at_utc(self) -> str:
        """Return the durable recovery anchor timestamp."""
        return self.anchor_at_utc

    @property
    def duration_seconds(self) -> int:
        """Return the duration preserved by the checkpoint (or session row)."""
        if self.checkpoint is not None:
            return self.checkpoint.duration_seconds
        return self.session.duration_seconds

    @property
    def rx_bytes(self) -> int:
        """Return the downloaded bytes preserved by the checkpoint (or session row)."""
        if self.checkpoint is not None:
            return self.checkpoint.rx_bytes
        return self.session.rx_bytes

    @property
    def tx_bytes(self) -> int:
        """Return the uploaded bytes preserved by the checkpoint (or session row)."""
        if self.checkpoint is not None:
            return self.checkpoint.tx_bytes
        return self.session.tx_bytes

    @property
    def total_bytes(self) -> int:
        """Return preserved downloaded plus uploaded bytes."""
        return self.rx_bytes + self.tx_bytes

    def gap_seconds(self, now_utc: str | None = None) -> int:
        """Return the unmeasured interval since the last durable anchor."""
        end = now_utc or self.detected_at_utc
        return recovery_gap_seconds(self.anchor_at_utc, end)


class RecoveryService:
    """Detect and resolve the single unfinished session after an unclean exit."""

    def __init__(
        self,
        repository: Repository,
        clock: Clock | None = None,
        session_service: SessionService | None = None,
        notifier=None,
    ) -> None:
        self.repository = repository
        self.clock = clock or SystemClock()
        self.session_service = session_service
        self.notifier = notifier
        self.logger = get_diagnostic_logger()
        self._candidate: RecoveryCandidate | None = None
        self._resolved: set[int] = set()

    # -- detection -----------------------------------------------------

    @property
    def pending_candidate(self) -> RecoveryCandidate | None:
        """Return the last detected candidate, if it is still unresolved."""
        return self._candidate

    def detect(self, now_utc: str | None = None) -> RecoveryCandidate | None:
        """Find an unfinished session and mark a stale ``active`` row ``interrupted``.

        Detection is idempotent: an already interrupted row keeps its state, and a
        session resolved by this process is never offered again.
        """
        now_iso = now_utc or self.clock.now_utc_iso()
        session = self.repository.get_open_session()
        if session is None or session.id in self._resolved:
            self._candidate = None
            return None
        if session.state == "active":
            session.state = "interrupted"
            session.updated_at_utc = now_iso
            self.repository.update_session(session)
            self.logger.warning(
                "recovery_detected",
                f"session {session.id} was active at startup; marked interrupted",
            )
        connection = self.repository.get_connection(session.connection_id)
        if connection is None:
            self.logger.error(
                "recovery_connection_missing",
                f"session {session.id} references a missing connection",
            )
            return None
        checkpoint = self.repository.get_checkpoint(session.id)
        candidate = RecoveryCandidate(
            session=session,
            connection=connection,
            checkpoint=checkpoint,
            anchor_at_utc=self._anchor(session, checkpoint),
            detected_at_utc=now_iso,
        )
        self._candidate = candidate
        return candidate

    @staticmethod
    def _anchor(
        session: Session, checkpoint: SessionCheckpoint | None
    ) -> str:
        """Return the newest durable timestamp that bounds lost usage."""
        if checkpoint is not None:
            return checkpoint.checked_at_utc
        return session.updated_at_utc or session.started_at_utc

    # -- resolution ----------------------------------------------------

    def resume(
        self, candidate: RecoveryCandidate | None = None, now_utc: str | None = None
    ) -> LiveSnapshot:
        """Continue an interrupted session with a visible gap and fresh counters."""
        candidate = self._require(candidate)
        if self.session_service is None:
            raise RecoveryResumeUnavailable(
                "resuming requires a live session service"
            )
        now_iso = now_utc or self.clock.now_utc_iso()
        gap = candidate.gap_seconds(now_iso)
        self._record_recovery_gap(candidate, now_iso, gap)
        candidate.session.duration_seconds = candidate.duration_seconds
        candidate.session.rx_bytes = candidate.rx_bytes
        candidate.session.tx_bytes = candidate.tx_bytes
        candidate.session.recovery_gap_seconds += gap
        candidate.session.updated_at_utc = now_iso
        self.repository.update_session(candidate.session)
        try:
            snapshot = self.session_service.resume_session(
                candidate.session,
                candidate.connection,
                candidate.checkpoint,
                now_utc=now_iso,
            )
        except SessionServiceError as exc:
            raise RecoveryError(str(exc)) from exc
        self._resolved.add(candidate.session_id)
        self._candidate = None
        return snapshot

    def finalize(
        self, candidate: RecoveryCandidate | None = None, now_utc: str | None = None
    ) -> Session:
        """End an interrupted session at its last checkpoint and mark it recovered."""
        candidate = self._require(candidate)
        now_iso = now_utc or self.clock.now_utc_iso()
        gap = candidate.gap_seconds(now_iso)
        self._record_recovery_gap(candidate, now_iso, gap)

        session = candidate.session
        session.state = "recovered"
        session.ended_at_utc = candidate.anchor_at_utc
        session.duration_seconds = candidate.duration_seconds
        session.rx_bytes = candidate.rx_bytes
        session.tx_bytes = candidate.tx_bytes
        session.recovery_gap_seconds += gap
        session.updated_at_utc = now_iso
        self.repository.update_session(session)
        if session.id is not None:
            self.repository.delete_checkpoint(session.id)
        if self.session_service is not None:
            self.session_service.notify_statistics_changed()
        self._resolved.add(candidate.session_id)
        self._candidate = None
        return session

    def _require(
        self, candidate: RecoveryCandidate | None
    ) -> RecoveryCandidate:
        candidate = candidate or self._candidate
        if candidate is None:
            raise NoInterruptedSession(
                "no unfinished session is awaiting recovery"
            )
        return candidate

    def _record_recovery_gap(
        self, candidate: RecoveryCandidate, now_iso: str, gap: int
    ) -> None:
        if gap <= 0:
            return
        self.repository.insert_gap(
            SessionGap(
                session_id=candidate.session_id,
                kind="recovery",
                started_at_utc=candidate.anchor_at_utc,
                ended_at_utc=now_iso,
                duration_seconds=gap,
                note="app unavailable between checkpoint and recovery",
            )
        )


__all__ = [
    "RecoveryError",
    "NoInterruptedSession",
    "RecoveryResumeUnavailable",
    "RecoveryCandidate",
    "RecoveryService",
    "recovery_gap_seconds",
]
