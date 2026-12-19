"""SQLite connection factory, pragmas, row mappers, and repository operations.

Only this module knows the SQL schema. Domain objects are passed in and out so callers never
depend on ``sqlite3.Row``. The database is the sole persistent store and is confined to the
application's XDG data directory.
"""

from __future__ import annotations

import os
import sqlite3
from dataclasses import dataclass
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Sequence

from ..constants import (
    SETTING_DESIGNATED_CONNECTION_ID,
    default_database_path,
)
from ..domain.models import (
    AlertEvent,
    AlertRule,
    AppSetting,
    Connection,
    PeriodSessionRow,
    PeriodStatistics,
    Session,
    SessionCheckpoint,
    SessionDetail,
    SessionGap,
    SessionSummary,
    SpeedBaseline,
    SpeedDropEvent,
    UsageCycle,
    UsageSample,
)
from ..domain.periods import Period
from ..domain.units import parse_utc, to_local
from .migrations import run_migrations


def utc_now_iso() -> str:
    """Return the current UTC time as an ISO 8601 string ending in ``Z``."""
    return (
        datetime.now(timezone.utc)
        .isoformat(timespec="seconds")
        .replace("+00:00", "Z")
    )


def _chunked(values: Sequence[int], size: int):
    """Yield bounded slices so SQL ``IN`` clauses stay below SQLite's variable limit."""
    for index in range(0, len(values), size):
        yield list(values[index : index + size])


IDENTITY_CONFIRMED_PREFIX = "identity_confirmed:"
IDENTITY_INTERFACE_PREFIX = "identity_interface:"


class IdentityError(ValueError):
    """Raised when a connection cannot be given a safe composite identity."""


class ConnectionConfirmationRequired(RuntimeError):
    """Raised when merging a provisional or ambiguous identity needs the user."""


class DatabaseOpenError(RuntimeError):
    """The local database could not be opened without risking recoverable data."""

    def __init__(
        self, path: object, message: str, storage_unavailable: bool = False
    ) -> None:
        self.path = str(path)
        self.storage_unavailable = storage_unavailable
        super().__init__(message)


class FreshStartConfirmationRequired(RuntimeError):
    """A fresh database was requested without explicit user confirmation."""


def _storage_unavailable(error: BaseException) -> bool:
    """Classify errors that mean no writable storage rather than corruption."""
    if isinstance(error, OSError):
        return True
    message = str(error).lower()
    markers = (
        "readonly",
        "read-only",
        "unable to open",
        "disk i/o",
        "disk is full",
        "no space",
        "permission denied",
        "database is locked",
    )
    return any(marker in message for marker in markers)


def normalize_nm_uuid(value: str | None) -> str | None:
    """Normalize a NetworkManager UUID to lowercase, or return None."""
    if value is None:
        return None
    text = str(value).strip()
    return text.lower() or None


def normalize_bssid(value: str | None) -> str | None:
    """Normalize a BSSID to uppercase colon-separated hexadecimal."""
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    compact = "".join(character for character in text if character not in ":-. ")
    if len(compact) != 12 or any(character not in "0123456789abcdefABCDEF" for character in compact):
        raise IdentityError(f"invalid BSSID: {value!r}")
    compact = compact.upper()
    return ":".join(compact[index : index + 2] for index in range(0, 12, 2))


def encode_identity_component(value: str) -> str:
    """Percent-encode identity delimiters so components cannot collide."""
    return str(value).replace("%", "%25").replace("|", "%7C").replace(":", "%3A")


def _identity_value(value: str | None) -> str | None:
    if value is None:
        return None
    text = str(value)
    return text if text != "" else None


def _identity_fields(
    nm_uuid: str | None,
    ssid: str | None,
    bssid: str | None,
    device_type: str,
    display_name: str | None,
    interface_name: str | None,
) -> dict[str, str | None]:
    return {
        "uuid": normalize_nm_uuid(nm_uuid),
        "ssid": _identity_value(ssid),
        "bssid": normalize_bssid(bssid),
        "type": _identity_value(device_type),
        "name": _identity_value(display_name),
        "interface": _identity_value(interface_name),
    }


def identity_candidates(
    nm_uuid: str | None = None,
    ssid: str | None = None,
    bssid: str | None = None,
    device_type: str = "other",
    display_name: str | None = None,
    interface_name: str | None = None,
) -> list[str]:
    """Return identity keys in the documented matching order.

    The first key is the canonical composite key. Later keys are progressively weaker
    fallbacks used only for matching; ambiguous matches must still be confirmed.
    """
    fields = _identity_fields(
        nm_uuid, ssid, bssid, device_type, display_name, interface_name
    )
    uuid, ssid_value = fields["uuid"], fields["ssid"]
    bssid_value, type_value = fields["bssid"], fields["type"]
    name_value = fields["name"]
    candidates: list[str] = []

    if uuid and ssid_value:
        candidates.append(
            f"uuid:{uuid}|ssid:{encode_identity_component(ssid_value)}"
        )
    if ssid_value and bssid_value:
        candidates.append(
            f"ssid:{encode_identity_component(ssid_value)}|bssid:{bssid_value}"
        )
    if uuid and type_value:
        candidates.append(f"uuid:{uuid}|type:{type_value}")
    if type_value and name_value:
        candidates.append(
            f"type:{type_value}|name:{encode_identity_component(name_value)}"
        )

    unique: list[str] = []
    for candidate in candidates:
        if candidate not in unique:
            unique.append(candidate)
    if not unique:
        raise IdentityError(
            "a connection needs a UUID, SSID, BSSID, or display name for identity; "
            "an interface name alone is never sufficient"
        )
    return unique


def compute_identity_key(
    nm_uuid: str | None = None,
    ssid: str | None = None,
    bssid: str | None = None,
    device_type: str = "other",
    display_name: str | None = None,
    interface_name: str | None = None,
) -> str:
    """Return the canonical composite identity key for a connection."""
    return identity_candidates(
        nm_uuid=nm_uuid,
        ssid=ssid,
        bssid=bssid,
        device_type=device_type,
        display_name=display_name,
        interface_name=interface_name,
    )[0]


def is_provisional_identity(identity_key: str) -> bool:
    """Return True for the type+name fallback that always needs confirmation."""
    return identity_key.startswith("type:")


@dataclass(frozen=True)
class IdentityMatch:
    """Result of matching observed connection fields against saved connections."""

    identity_key: str
    candidates: tuple[Connection, ...] = ()
    ambiguous: bool = False
    provisional: bool = False
    requires_confirmation: bool = False

    @property
    def connection(self) -> Connection | None:
        """Return the single unambiguous match, if one exists."""
        if self.ambiguous or len(self.candidates) != 1:
            return None
        return self.candidates[0]


def _is_memory_path(path: str | os.PathLike[str]) -> bool:
    return str(path) == ":memory:"


def open_connection(path: str | os.PathLike[str] | None = None) -> sqlite3.Connection:
    """Open a configured SQLite connection, creating the data directory if needed."""
    target = default_database_path() if path is None else Path(path)
    if not _is_memory_path(target):
        target = Path(target)
        directory = target.parent
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        try:
            os.chmod(directory, 0o700)
        except OSError:  # pragma: no cover - best-effort hardening
            pass
        connection = sqlite3.connect(str(target))
    else:
        connection = sqlite3.connect(":memory:")

    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA journal_mode = WAL")
    connection.execute("PRAGMA foreign_keys = ON")
    connection.execute("PRAGMA busy_timeout = 5000")
    connection.execute("PRAGMA synchronous = NORMAL")

    if not _is_memory_path(target):
        try:
            os.chmod(target, 0o600)
        except OSError:  # pragma: no cover - best-effort hardening
            pass
    return connection


class Repository:
    """Thin, explicit SQLite repository for every persisted entity."""

    def __init__(self, connection: sqlite3.Connection) -> None:
        self.connection = connection

    # -- lifecycle -----------------------------------------------------

    def close(self) -> None:
        """Close the underlying SQLite connection."""
        self.connection.close()

    def __enter__(self) -> "Repository":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()

    def execute(self, sql: str, parameters: Sequence[object] = ()) -> sqlite3.Cursor:
        """Execute a statement and return the cursor (used by tests and migrations)."""
        return self.connection.execute(sql, parameters)

    # -- connections ---------------------------------------------------

    def insert_connection(self, item: Connection) -> Connection:
        """Insert a connection and set its generated identifier."""
        cursor = self.connection.execute(
            """
            INSERT INTO connections (
                identity_key, nm_uuid, ssid, bssid, interface_name,
                device_type, display_name, first_seen_at_utc, last_seen_at_utc,
                created_at_utc, updated_at_utc
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                item.identity_key,
                item.nm_uuid,
                item.ssid,
                item.bssid,
                item.interface_name,
                item.device_type,
                item.display_name,
                item.first_seen_at_utc,
                item.last_seen_at_utc,
                item.created_at_utc,
                item.updated_at_utc,
            ),
        )
        self.connection.commit()
        item.id = int(cursor.lastrowid)
        return item

    def get_connection(self, connection_id: int) -> Connection | None:
        """Return one connection by identifier, or None."""
        row = self.connection.execute(
            "SELECT * FROM connections WHERE id = ?", (connection_id,)
        ).fetchone()
        return _connection_from_row(row) if row else None

    def get_connection_by_identity(self, identity_key: str) -> Connection | None:
        """Return one connection by normalized identity key, or None."""
        row = self.connection.execute(
            "SELECT * FROM connections WHERE identity_key = ?", (identity_key,)
        ).fetchone()
        return _connection_from_row(row) if row else None

    def list_connections(self) -> list[Connection]:
        """Return all known connections ordered by display name."""
        rows = self.connection.execute(
            "SELECT * FROM connections ORDER BY display_name COLLATE NOCASE, id"
        ).fetchall()
        return [_connection_from_row(row) for row in rows]

    def update_connection(self, item: Connection) -> Connection:
        """Update a connection row; its identifier must be set."""
        if item.id is None:
            raise ValueError("connection id is required for update")
        self.connection.execute(
            """
            UPDATE connections SET
                identity_key = ?, nm_uuid = ?, ssid = ?, bssid = ?,
                interface_name = ?, device_type = ?, display_name = ?,
                first_seen_at_utc = ?, last_seen_at_utc = ?,
                created_at_utc = ?, updated_at_utc = ?
            WHERE id = ?
            """,
            (
                item.identity_key,
                item.nm_uuid,
                item.ssid,
                item.bssid,
                item.interface_name,
                item.device_type,
                item.display_name,
                item.first_seen_at_utc,
                item.last_seen_at_utc,
                item.created_at_utc,
                item.updated_at_utc,
                item.id,
            ),
        )
        self.connection.commit()
        return item

    def delete_connection(self, connection_id: int) -> bool:
        """Delete a connection; RESTRICT preserves sessions that reference it."""
        cursor = self.connection.execute(
            "DELETE FROM connections WHERE id = ?", (connection_id,)
        )
        self.connection.commit()
        return cursor.rowcount > 0

    # -- connection identity and metadata -------------------------------

    def match_connection(
        self,
        *,
        nm_uuid: str | None = None,
        ssid: str | None = None,
        bssid: str | None = None,
        interface_name: str | None = None,
        device_type: str = "other",
        display_name: str | None = None,
    ) -> IdentityMatch:
        """Match observation fields to saved connections without merging ambiguity."""
        candidates_keys = identity_candidates(
            nm_uuid=nm_uuid,
            ssid=ssid,
            bssid=bssid,
            interface_name=interface_name,
            device_type=device_type,
            display_name=display_name,
        )
        placeholders = ",".join("?" for _ in candidates_keys)
        rows = self.connection.execute(
            f"SELECT * FROM connections WHERE identity_key IN ({placeholders})",
            candidates_keys,
        ).fetchall()
        matches: list[Connection] = []
        seen: set[int] = set()
        for row in rows:
            item = _connection_from_row(row)
            if item.id is not None and item.id not in seen:
                seen.add(item.id)
                matches.append(item)
        canonical = candidates_keys[0]
        ambiguous = len(matches) > 1
        provisional = is_provisional_identity(canonical)
        requires_confirmation = ambiguous or self.requires_confirmation(canonical)
        return IdentityMatch(
            identity_key=canonical,
            candidates=tuple(matches),
            ambiguous=ambiguous,
            provisional=provisional,
            requires_confirmation=requires_confirmation,
        )

    def record_connection_observation(
        self,
        *,
        nm_uuid: str | None = None,
        ssid: str | None = None,
        bssid: str | None = None,
        interface_name: str | None = None,
        device_type: str = "other",
        display_name: str | None = None,
        observed_at_utc: str | None = None,
        confirmed: bool = False,
        confirm_connection_id: int | None = None,
    ) -> Connection:
        """Insert or refresh a connection observed through NetworkManager.

        Provisional or ambiguous identities are stored only after an explicit user
        confirmation. If an ambiguous observation is confirmed against an existing
        connection, ``confirm_connection_id`` identifies the chosen row.
        """
        timestamp = observed_at_utc or utc_now_iso()
        match = self.match_connection(
            nm_uuid=nm_uuid,
            ssid=ssid,
            bssid=bssid,
            interface_name=interface_name,
            device_type=device_type,
            display_name=display_name,
        )
        if match.ambiguous:
            if not confirmed or confirm_connection_id is None:
                raise ConnectionConfirmationRequired(
                    "multiple saved connections match this observation; "
                    "explicit confirmation is required"
                )
            existing = self.get_connection(confirm_connection_id)
            if existing is None:
                raise ConnectionConfirmationRequired(
                    "the confirmed connection identifier does not exist"
                )
            self.confirm_identity(existing.identity_key)
            return existing

        provisional = is_provisional_identity(match.identity_key)
        if match.connection is None and provisional and not confirmed:
            raise ConnectionConfirmationRequired(
                "the provisional type+name identity requires explicit confirmation"
            )

        connection = match.connection
        normalized_interface = _identity_value(interface_name)
        if connection is None:
            connection = Connection(
                identity_key=match.identity_key,
                nm_uuid=normalize_nm_uuid(nm_uuid),
                ssid=_identity_value(ssid),
                bssid=normalize_bssid(bssid),
                interface_name=normalized_interface,
                device_type=device_type,
                display_name=display_name or ssid or normalized_interface or "Connection",
                first_seen_at_utc=timestamp,
                last_seen_at_utc=timestamp,
                created_at_utc=timestamp,
                updated_at_utc=timestamp,
            )
            connection = self.insert_connection(connection)
        else:
            collision = (
                provisional
                and connection.interface_name
                and normalized_interface
                and connection.interface_name != normalized_interface
            )
            if collision and not confirmed:
                self.set_setting(
                    f"identity_collision:{match.identity_key}",
                    normalized_interface,
                    timestamp,
                )
            else:
                connection.last_seen_at_utc = timestamp
                connection.display_name = (
                    display_name or ssid or connection.display_name
                )
                if normalized_interface:
                    connection.interface_name = normalized_interface
                connection.updated_at_utc = timestamp
                self.update_connection(connection)

        if confirmed:
            self.confirm_identity(match.identity_key)
        return connection

    def confirm_identity(self, identity_key: str, updated_at_utc: str | None = None) -> AppSetting:
        """Record that the user explicitly confirmed an identity key."""
        return self.set_setting(
            f"{IDENTITY_CONFIRMED_PREFIX}{identity_key}", "1", updated_at_utc
        )

    def is_identity_confirmed(self, identity_key: str) -> bool:
        """Return True when the user explicitly confirmed this identity."""
        return (
            self.get_setting_value(f"{IDENTITY_CONFIRMED_PREFIX}{identity_key}") == "1"
        )

    def requires_confirmation(self, identity_key: str) -> bool:
        """Return True when an identity must not count without user confirmation."""
        collision = (
            self.get_setting_value(f"identity_collision:{identity_key}") is not None
        )
        if is_provisional_identity(identity_key):
            return collision or not self.is_identity_confirmed(identity_key)
        return collision

    # -- sessions ------------------------------------------------------

    def insert_session(self, item: Session) -> Session:
        """Insert a session and set its generated identifier."""
        cursor = self.connection.execute(
            """
            INSERT INTO sessions (
                connection_id, started_at_utc, ended_at_utc, duration_seconds,
                rx_bytes, tx_bytes, state, recovery_gap_seconds,
                created_at_utc, updated_at_utc
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                item.connection_id,
                item.started_at_utc,
                item.ended_at_utc,
                item.duration_seconds,
                item.rx_bytes,
                item.tx_bytes,
                item.state,
                item.recovery_gap_seconds,
                item.created_at_utc,
                item.updated_at_utc,
            ),
        )
        self.connection.commit()
        item.id = int(cursor.lastrowid)
        return item

    def get_session(self, session_id: int) -> Session | None:
        """Return one session by identifier, or None."""
        row = self.connection.execute(
            "SELECT * FROM sessions WHERE id = ?", (session_id,)
        ).fetchone()
        return _session_from_row(row) if row else None

    def get_open_session(self) -> Session | None:
        """Return the single active or interrupted session, if any."""
        row = self.connection.execute(
            "SELECT * FROM sessions WHERE state IN ('active','interrupted') LIMIT 1"
        ).fetchone()
        return _session_from_row(row) if row else None

    def list_sessions(self, limit: int = 100, offset: int = 0) -> list[Session]:
        """Return sessions newest-first using bounded pagination."""
        if limit <= 0:
            raise ValueError("limit must be positive")
        if offset < 0:
            raise ValueError("offset must be non-negative")
        rows = self.connection.execute(
            """
            SELECT * FROM sessions
            ORDER BY started_at_utc DESC, id DESC
            LIMIT ? OFFSET ?
            """,
            (limit, offset),
        ).fetchall()
        return [_session_from_row(row) for row in rows]

    def count_sessions(self) -> int:
        """Return the total number of sessions."""
        row = self.connection.execute("SELECT COUNT(*) FROM sessions").fetchone()
        return int(row[0]) if row else 0

    @staticmethod
    def _summary_filter(
        connection_id: int | None = None,
        start_at_utc: str | None = None,
        end_at_utc: str | None = None,
    ) -> tuple[str, list[object]]:
        """Build the shared WHERE clause for filtered history rows."""
        clauses: list[str] = []
        parameters: list[object] = []
        if connection_id is not None:
            clauses.append("s.connection_id = ?")
            parameters.append(int(connection_id))
        if start_at_utc is not None:
            # Sessions overlapping the window, not only those starting inside it.
            clauses.append("(s.ended_at_utc IS NULL OR s.ended_at_utc > ?)")
            parameters.append(start_at_utc)
        if end_at_utc is not None:
            clauses.append("s.started_at_utc < ?")
            parameters.append(end_at_utc)
        where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
        return where, parameters

    def count_sessions_filtered(
        self,
        connection_id: int | None = None,
        start_at_utc: str | None = None,
        end_at_utc: str | None = None,
    ) -> int:
        """Count sessions matching a connection and/or overlap window."""
        where, parameters = self._summary_filter(
            connection_id, start_at_utc, end_at_utc
        )
        row = self.connection.execute(
            f"SELECT COUNT(*) FROM sessions s{where}", parameters
        ).fetchone()
        return int(row[0]) if row else 0

    def list_session_summaries_filtered(
        self,
        limit: int = 50,
        offset: int = 0,
        connection_id: int | None = None,
        start_at_utc: str | None = None,
        end_at_utc: str | None = None,
    ) -> list[SessionSummary]:
        """Return filtered reverse-chronological history rows with bounded paging."""
        if limit <= 0:
            raise ValueError("limit must be positive")
        if offset < 0:
            raise ValueError("offset must be non-negative")
        where, parameters = self._summary_filter(
            connection_id, start_at_utc, end_at_utc
        )
        rows = self.connection.execute(
            self._SUMMARY_SELECT
            + where
            + self._SUMMARY_ORDER
            + " LIMIT ? OFFSET ?",
            [*parameters, limit, offset],
        ).fetchall()
        return [_summary_from_row(row) for row in rows]

    _SUMMARY_SELECT = """
        SELECT
            s.id, s.connection_id, s.started_at_utc, s.ended_at_utc,
            s.duration_seconds, s.rx_bytes, s.tx_bytes, s.state,
            s.recovery_gap_seconds,
            c.display_name AS connection_name,
            c.device_type AS connection_device_type,
            COALESCE(g.gap_count, 0) AS gap_count,
            COALESCE(d.drop_count, 0) AS drop_count
        FROM sessions s
        JOIN connections c ON c.id = s.connection_id
        LEFT JOIN (
            SELECT session_id, COUNT(*) AS gap_count
            FROM session_gaps GROUP BY session_id
        ) g ON g.session_id = s.id
        LEFT JOIN (
            SELECT session_id, COUNT(*) AS drop_count
            FROM speed_drop_events GROUP BY session_id
        ) d ON d.session_id = s.id
    """
    _SUMMARY_ORDER = " ORDER BY s.started_at_utc DESC, s.id DESC"

    def list_session_summaries(
        self, limit: int = 50, offset: int = 0
    ) -> list[SessionSummary]:
        """Return reverse-chronological history rows with bounded pagination."""
        if limit <= 0:
            raise ValueError("limit must be positive")
        if offset < 0:
            raise ValueError("offset must be non-negative")
        rows = self.connection.execute(
            self._SUMMARY_SELECT + self._SUMMARY_ORDER + " LIMIT ? OFFSET ?",
            (limit, offset),
        ).fetchall()
        return [_summary_from_row(row) for row in rows]

    def iter_session_summaries(self, page_size: int = 200):
        """Yield every summary using keyset pages instead of growing offsets."""
        if page_size <= 0:
            raise ValueError("page_size must be positive")
        last_started: str | None = None
        last_id: int | None = None
        while True:
            if last_started is None:
                rows = self.connection.execute(
                    self._SUMMARY_SELECT + self._SUMMARY_ORDER + " LIMIT ?",
                    (page_size,),
                ).fetchall()
            else:
                rows = self.connection.execute(
                    self._SUMMARY_SELECT
                    + " WHERE (s.started_at_utc < ? OR"
                    " (s.started_at_utc = ? AND s.id < ?))"
                    + self._SUMMARY_ORDER
                    + " LIMIT ?",
                    (last_started, last_started, last_id, page_size),
                ).fetchall()
            if not rows:
                return
            for row in rows:
                summary = _summary_from_row(row)
                last_started = summary.started_at_utc
                last_id = summary.id
                yield summary
            if len(rows) < page_size:
                return

    def get_session_detail(self, session_id: int) -> SessionDetail | None:
        """Return a saved session with its connection, gaps, and drop events."""
        session = self.get_session(session_id)
        if session is None:
            return None
        connection = self.get_connection(session.connection_id)
        if connection is None:
            return None
        return SessionDetail(
            session=session,
            connection=connection,
            gaps=tuple(self.list_gaps(session_id)),
            drop_events=tuple(self.list_speed_drops(session_id=session_id)),
        )

    def total_usage_bytes(self) -> int:
        """Return the sum of downloaded and uploaded bytes across all sessions."""
        row = self.connection.execute(
            "SELECT COALESCE(SUM(rx_bytes + tx_bytes), 0) FROM sessions"
        ).fetchone()
        return int(row[0]) if row else 0

    def total_session_seconds(self) -> int:
        """Return summed session duration, used to verify deletion invalidation."""
        row = self.connection.execute(
            "SELECT COALESCE(SUM(duration_seconds), 0) FROM sessions"
        ).fetchone()
        return int(row[0]) if row else 0

    def update_session(self, item: Session) -> Session:
        """Update mutable session fields."""
        if item.id is None:
            raise ValueError("session id is required for update")
        self.connection.execute(
            """
            UPDATE sessions SET
                connection_id = ?, started_at_utc = ?, ended_at_utc = ?,
                duration_seconds = ?, rx_bytes = ?, tx_bytes = ?,
                state = ?, recovery_gap_seconds = ?,
                created_at_utc = ?, updated_at_utc = ?
            WHERE id = ?
            """,
            (
                item.connection_id,
                item.started_at_utc,
                item.ended_at_utc,
                item.duration_seconds,
                item.rx_bytes,
                item.tx_bytes,
                item.state,
                item.recovery_gap_seconds,
                item.created_at_utc,
                item.updated_at_utc,
                item.id,
            ),
        )
        self.connection.commit()
        return item

    def delete_session(self, session_id: int) -> bool:
        """Delete a session and cascade to its samples, gaps, checkpoint, and drops."""
        cursor = self.connection.execute(
            "DELETE FROM sessions WHERE id = ?", (session_id,)
        )
        self.connection.commit()
        return cursor.rowcount > 0

    # -- samples -------------------------------------------------------

    def insert_usage_sample(self, item: UsageSample) -> UsageSample:
        """Insert one persisted usage sample."""
        cursor = self.connection.execute(
            """
            INSERT INTO usage_samples (
                session_id, sampled_at_utc, interval_seconds,
                rx_bytes_cumulative, tx_bytes_cumulative,
                rx_delta_bytes, tx_delta_bytes, down_mbps, up_mbps, link_quality
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                item.session_id,
                item.sampled_at_utc,
                item.interval_seconds,
                item.rx_bytes_cumulative,
                item.tx_bytes_cumulative,
                item.rx_delta_bytes,
                item.tx_delta_bytes,
                item.down_mbps,
                item.up_mbps,
                item.link_quality,
            ),
        )
        self.connection.commit()
        item.id = int(cursor.lastrowid)
        return item

    def list_usage_samples(self, session_id: int) -> list[UsageSample]:
        """Return a session's samples in chronological order."""
        rows = self.connection.execute(
            "SELECT * FROM usage_samples WHERE session_id = ? ORDER BY sampled_at_utc, id",
            (session_id,),
        ).fetchall()
        return [_usage_sample_from_row(row) for row in rows]

    def count_usage_samples(self, session_id: int) -> int:
        """Return how many samples a session has."""
        row = self.connection.execute(
            "SELECT COUNT(*) FROM usage_samples WHERE session_id = ?", (session_id,)
        ).fetchone()
        return int(row[0]) if row else 0

    def get_last_usage_sample(self, session_id: int) -> UsageSample | None:
        """Return a session's most recent sample, or None."""
        row = self.connection.execute(
            """
            SELECT * FROM usage_samples
            WHERE session_id = ?
            ORDER BY sampled_at_utc DESC, id DESC
            LIMIT 1
            """,
            (session_id,),
        ).fetchone()
        return _usage_sample_from_row(row) if row else None

    # -- recovery anchors ---------------------------------------------

    def sum_recovery_gap_seconds(self, session_id: int) -> int:
        """Return the recorded recovery gaps for one session."""
        row = self.connection.execute(
            """
            SELECT COALESCE(SUM(duration_seconds), 0) FROM session_gaps
            WHERE session_id = ? AND kind = 'recovery'
            """,
            (session_id,),
        ).fetchone()
        return int(row[0]) if row else 0

    # -- statistics ----------------------------------------------------

    def list_period_session_rows(
        self, period: Period, now_utc: str | None = None
    ) -> list[PeriodSessionRow]:
        """Return period-attributed rows for sessions with an in-period sample."""
        return self.list_session_rows_between(
            period.start_utc_iso, period.end_utc_iso, now_utc=now_utc
        )

    def list_session_rows_between(
        self,
        start_at_utc: str | None = None,
        end_at_utc: str | None = None,
        connection_id: int | None = None,
        now_utc: str | None = None,
    ) -> list[PeriodSessionRow]:
        """Return range-attributed rows for sessions with a sample in the window.

        Usage values come from ``usage_samples`` deltas whose timestamps fall inside
        the half-open UTC window. Duration is the session interval intersected with
        the window, excluding only recovery-gap overlap; connection/suspend gaps
        remain counted. Suspected drops are counted by ``started_at_utc`` inside the
        window. An optional connection identifier narrows every value to one hotspot.
        """
        clauses: list[str] = []
        parameters: list[object] = []
        if start_at_utc is not None:
            clauses.append("us.sampled_at_utc >= ?")
            parameters.append(start_at_utc)
        if end_at_utc is not None:
            clauses.append("us.sampled_at_utc < ?")
            parameters.append(end_at_utc)
        if connection_id is not None:
            clauses.append("s.connection_id = ?")
            parameters.append(int(connection_id))
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        current_iso = now_utc or utc_now_iso()
        rows = self.connection.execute(
            f"""
            SELECT
                s.id AS session_id,
                s.connection_id,
                c.display_name AS connection_name,
                c.device_type AS connection_device_type,
                s.started_at_utc,
                s.ended_at_utc,
                s.state,
                SUM(us.rx_delta_bytes) AS rx_bytes,
                SUM(us.tx_delta_bytes) AS tx_bytes
            FROM sessions s
            JOIN connections c ON c.id = s.connection_id
            JOIN usage_samples us ON us.session_id = s.id
            {where}
            GROUP BY s.id
            ORDER BY s.started_at_utc DESC, s.id DESC
            """,
            parameters,
        ).fetchall()
        if not rows:
            return []

        session_ids = [int(row["session_id"]) for row in rows]
        recovery_gaps: dict[int, list[tuple[str, str]]] = {
            session_id: [] for session_id in session_ids
        }
        for chunk in _chunked(session_ids, 900):
            placeholders = ",".join("?" for _ in chunk)
            gap_rows = self.connection.execute(
                f"""
                SELECT session_id, started_at_utc, ended_at_utc
                FROM session_gaps
                WHERE kind = 'recovery' AND session_id IN ({placeholders})
                ORDER BY started_at_utc, id
                """,
                chunk,
            ).fetchall()
            for gap in gap_rows:
                recovery_gaps[int(gap["session_id"])].append(
                    (gap["started_at_utc"], gap["ended_at_utc"])
                )

        drop_start = start_at_utc or "0000-01-01T00:00:00Z"
        drop_end = end_at_utc or "9999-12-31T23:59:59Z"
        drop_counts: dict[int, int] = {session_id: 0 for session_id in session_ids}
        for chunk in _chunked(session_ids, 900):
            placeholders = ",".join("?" for _ in chunk)
            drop_rows = self.connection.execute(
                f"""
                SELECT session_id, COUNT(*) AS drop_count
                FROM speed_drop_events
                WHERE started_at_utc >= ? AND started_at_utc < ?
                  AND session_id IN ({placeholders})
                GROUP BY session_id
                """,
                [drop_start, drop_end, *chunk],
            ).fetchall()
            for drop in drop_rows:
                drop_counts[int(drop["session_id"])] = int(drop["drop_count"])

        period_start = (
            parse_utc(start_at_utc)
            if start_at_utc
            else datetime.min.replace(tzinfo=timezone.utc)
        )
        period_end = (
            parse_utc(end_at_utc)
            if end_at_utc
            else datetime.max.replace(tzinfo=timezone.utc)
        )
        current = parse_utc(current_iso)
        result: list[PeriodSessionRow] = []
        for row in rows:
            session_id = int(row["session_id"])
            session_start = parse_utc(row["started_at_utc"])
            session_end = (
                parse_utc(row["ended_at_utc"])
                if row["ended_at_utc"]
                else current
            )
            if session_end < session_start:
                session_end = session_start
            overlap_start = max(session_start, period_start)
            overlap_end = min(session_end, period_end)
            overlap_seconds = max(
                0, int((overlap_end - overlap_start).total_seconds())
            )
            recovery_seconds = 0
            for gap_start_text, gap_end_text in recovery_gaps[session_id]:
                gap_start = max(parse_utc(gap_start_text), overlap_start)
                gap_end = min(parse_utc(gap_end_text), overlap_end)
                if gap_end > gap_start:
                    recovery_seconds += int((gap_end - gap_start).total_seconds())
            recovery_seconds = min(recovery_seconds, overlap_seconds)
            duration_seconds = max(0, overlap_seconds - recovery_seconds)
            result.append(
                PeriodSessionRow(
                    session_id=session_id,
                    connection_id=int(row["connection_id"]),
                    connection_name=row["connection_name"],
                    connection_device_type=row["connection_device_type"],
                    started_at_utc=row["started_at_utc"],
                    ended_at_utc=row["ended_at_utc"],
                    state=row["state"],
                    rx_bytes=int(row["rx_bytes"] or 0),
                    tx_bytes=int(row["tx_bytes"] or 0),
                    duration_seconds=duration_seconds,
                    recovery_gap_seconds=recovery_seconds,
                    drop_count=drop_counts.get(session_id, 0),
                )
            )
        return result

    def period_statistics(
        self,
        period: Period,
        now_utc: str | None = None,
        connection_id: int | None = None,
    ) -> PeriodStatistics:
        """Return aggregated statistics for one local period."""
        return self.statistics_between(
            period.start_utc_iso,
            period.end_utc_iso,
            connection_id=connection_id,
            now_utc=now_utc,
            period_key=period.key,
            kind=period.kind,
            label=period.label,
        )

    def statistics_between(
        self,
        start_at_utc: str | None = None,
        end_at_utc: str | None = None,
        connection_id: int | None = None,
        now_utc: str | None = None,
        period_key: str = "",
        kind: str = "range",
        label: str = "",
    ) -> PeriodStatistics:
        """Aggregate range-attributed statistics for a UTC window and connection."""
        rows = tuple(
            self.list_session_rows_between(
                start_at_utc,
                end_at_utc,
                connection_id=connection_id,
                now_utc=now_utc,
            )
        )
        return PeriodStatistics(
            period_key=period_key,
            kind=kind,
            label=label,
            start_at_utc=start_at_utc or "",
            end_at_utc=end_at_utc or "",
            rx_bytes=sum(row.rx_bytes for row in rows),
            tx_bytes=sum(row.tx_bytes for row in rows),
            session_count=len(rows),
            duration_seconds=sum(row.duration_seconds for row in rows),
            recovery_gap_seconds=sum(row.recovery_gap_seconds for row in rows),
            drop_count=sum(row.drop_count for row in rows),
            rows=rows,
        )

    def aggregate_usage_by_day(
        self, start_at_utc: str, end_at_utc: str
    ) -> dict[str, tuple[int, int]]:
        """Group sample deltas by UTC day in SQL over a half-open interval."""
        rows = self.connection.execute(
            """
            SELECT substr(sampled_at_utc, 1, 10) AS bucket,
                   COALESCE(SUM(rx_delta_bytes), 0) AS rx_bytes,
                   COALESCE(SUM(tx_delta_bytes), 0) AS tx_bytes
            FROM usage_samples
            WHERE sampled_at_utc >= ? AND sampled_at_utc < ?
            GROUP BY bucket
            ORDER BY bucket
            """,
            (start_at_utc, end_at_utc),
        ).fetchall()
        return {
            str(row["bucket"]): (int(row["rx_bytes"]), int(row["tx_bytes"]))
            for row in rows
        }

    def aggregate_usage_by_month(
        self, start_at_utc: str, end_at_utc: str
    ) -> dict[str, tuple[int, int]]:
        """Group sample deltas by UTC month in SQL over a half-open interval."""
        rows = self.connection.execute(
            """
            SELECT substr(sampled_at_utc, 1, 7) AS bucket,
                   COALESCE(SUM(rx_delta_bytes), 0) AS rx_bytes,
                   COALESCE(SUM(tx_delta_bytes), 0) AS tx_bytes
            FROM usage_samples
            WHERE sampled_at_utc >= ? AND sampled_at_utc < ?
            GROUP BY bucket
            ORDER BY bucket
            """,
            (start_at_utc, end_at_utc),
        ).fetchall()
        return {
            str(row["bucket"]): (int(row["rx_bytes"]), int(row["tx_bytes"]))
            for row in rows
        }

    def aggregate_usage_by_week(
        self,
        start_at_utc: str,
        end_at_utc: str,
        tz=None,
    ) -> dict[str, tuple[int, int]]:
        """Group sample deltas into local ISO weeks (Monday start) in Python."""
        rows = self.connection.execute(
            """
            SELECT sampled_at_utc, rx_delta_bytes, tx_delta_bytes
            FROM usage_samples
            WHERE sampled_at_utc >= ? AND sampled_at_utc < ?
            ORDER BY sampled_at_utc, id
            """,
            (start_at_utc, end_at_utc),
        ).fetchall()
        totals: dict[str, list[int]] = {}
        for row in rows:
            local = to_local(row["sampled_at_utc"], tz)
            iso = local.date().isocalendar()
            key = f"{iso.year:04d}-W{iso.week:02d}"
            bucket = totals.setdefault(key, [0, 0])
            bucket[0] += int(row["rx_delta_bytes"])
            bucket[1] += int(row["tx_delta_bytes"])
        return {key: (values[0], values[1]) for key, values in totals.items()}

    # -- checkpoints ---------------------------------------------------

    def upsert_checkpoint(self, item: SessionCheckpoint) -> SessionCheckpoint:
        """Insert or replace the single checkpoint for a session."""
        self.connection.execute(
            """
            INSERT INTO session_checkpoints (
                session_id, checked_at_utc, duration_seconds, rx_bytes, tx_bytes,
                last_sample_at_utc, down_mbps_60s, up_mbps_60s,
                link_quality, connection_available
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(session_id) DO UPDATE SET
                checked_at_utc = excluded.checked_at_utc,
                duration_seconds = excluded.duration_seconds,
                rx_bytes = excluded.rx_bytes,
                tx_bytes = excluded.tx_bytes,
                last_sample_at_utc = excluded.last_sample_at_utc,
                down_mbps_60s = excluded.down_mbps_60s,
                up_mbps_60s = excluded.up_mbps_60s,
                link_quality = excluded.link_quality,
                connection_available = excluded.connection_available
            """,
            (
                item.session_id,
                item.checked_at_utc,
                item.duration_seconds,
                item.rx_bytes,
                item.tx_bytes,
                item.last_sample_at_utc,
                item.down_mbps_60s,
                item.up_mbps_60s,
                item.link_quality,
                1 if item.connection_available else 0,
            ),
        )
        self.connection.commit()
        return item

    def get_checkpoint(self, session_id: int) -> SessionCheckpoint | None:
        """Return a session's checkpoint, or None."""
        row = self.connection.execute(
            "SELECT * FROM session_checkpoints WHERE session_id = ?", (session_id,)
        ).fetchone()
        return _checkpoint_from_row(row) if row else None

    def delete_checkpoint(self, session_id: int) -> bool:
        """Delete a session's checkpoint."""
        cursor = self.connection.execute(
            "DELETE FROM session_checkpoints WHERE session_id = ?", (session_id,)
        )
        self.connection.commit()
        return cursor.rowcount > 0

    # -- gaps ----------------------------------------------------------

    def insert_gap(self, item: SessionGap) -> SessionGap:
        """Insert a visible measurement gap."""
        cursor = self.connection.execute(
            """
            INSERT INTO session_gaps (
                session_id, kind, started_at_utc, ended_at_utc,
                duration_seconds, note
            ) VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                item.session_id,
                item.kind,
                item.started_at_utc,
                item.ended_at_utc,
                item.duration_seconds,
                item.note,
            ),
        )
        self.connection.commit()
        item.id = int(cursor.lastrowid)
        return item

    def list_gaps(self, session_id: int) -> list[SessionGap]:
        """Return a session's gaps in chronological order."""
        rows = self.connection.execute(
            "SELECT * FROM session_gaps WHERE session_id = ? ORDER BY started_at_utc, id",
            (session_id,),
        ).fetchall()
        return [_gap_from_row(row) for row in rows]

    # -- baselines -----------------------------------------------------

    def upsert_baseline(self, item: SpeedBaseline) -> SpeedBaseline:
        """Insert or replace a connection/direction baseline."""
        self.connection.execute(
            """
            INSERT INTO speed_baselines (
                connection_id, direction, mbps, observation_seconds,
                sample_count, established_at_utc, updated_at_utc
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(connection_id, direction) DO UPDATE SET
                mbps = excluded.mbps,
                observation_seconds = excluded.observation_seconds,
                sample_count = excluded.sample_count,
                established_at_utc = excluded.established_at_utc,
                updated_at_utc = excluded.updated_at_utc
            """,
            (
                item.connection_id,
                item.direction,
                item.mbps,
                item.observation_seconds,
                item.sample_count,
                item.established_at_utc,
                item.updated_at_utc,
            ),
        )
        self.connection.commit()
        return item

    def get_baseline(self, connection_id: int, direction: str) -> SpeedBaseline | None:
        """Return one baseline, or None."""
        row = self.connection.execute(
            "SELECT * FROM speed_baselines WHERE connection_id = ? AND direction = ?",
            (connection_id, direction),
        ).fetchone()
        return _baseline_from_row(row) if row else None

    def list_baselines(self, connection_id: int | None = None) -> list[SpeedBaseline]:
        """Return baselines for one connection or all connections."""
        if connection_id is None:
            rows = self.connection.execute(
                "SELECT * FROM speed_baselines ORDER BY connection_id, direction"
            ).fetchall()
        else:
            rows = self.connection.execute(
                "SELECT * FROM speed_baselines WHERE connection_id = ? "
                "ORDER BY direction",
                (connection_id,),
            ).fetchall()
        return [_baseline_from_row(row) for row in rows]

    def delete_baselines(self, connection_id: int | None = None) -> int:
        """Delete one connection's baselines (or all) on recalibration."""
        if connection_id is None:
            cursor = self.connection.execute("DELETE FROM speed_baselines")
        else:
            cursor = self.connection.execute(
                "DELETE FROM speed_baselines WHERE connection_id = ?",
                (connection_id,),
            )
        self.connection.commit()
        return cursor.rowcount

    # -- speed drop events --------------------------------------------

    def insert_speed_drop(self, item: SpeedDropEvent) -> SpeedDropEvent:
        """Insert a suspected speed drop."""
        cursor = self.connection.execute(
            """
            INSERT INTO speed_drop_events (
                session_id, connection_id, direction, started_at_utc, ended_at_utc,
                observed_mbps, baseline_mbps, cycle_usage_bytes, link_quality,
                status, notified_at_utc, created_at_utc
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                item.session_id,
                item.connection_id,
                item.direction,
                item.started_at_utc,
                item.ended_at_utc,
                item.observed_mbps,
                item.baseline_mbps,
                item.cycle_usage_bytes,
                item.link_quality,
                item.status,
                item.notified_at_utc,
                item.created_at_utc,
            ),
        )
        self.connection.commit()
        item.id = int(cursor.lastrowid)
        return item

    def get_speed_drop(self, event_id: int) -> SpeedDropEvent | None:
        """Return a suspected speed drop by identifier."""
        row = self.connection.execute(
            "SELECT * FROM speed_drop_events WHERE id = ?", (event_id,)
        ).fetchone()
        return _drop_from_row(row) if row else None

    def get_active_speed_drop(
        self, connection_id: int, direction: str
    ) -> SpeedDropEvent | None:
        """Return the open suspected drop for a connection and direction."""
        row = self.connection.execute(
            """
            SELECT * FROM speed_drop_events
            WHERE connection_id = ? AND direction = ? AND ended_at_utc IS NULL
            ORDER BY started_at_utc DESC, id DESC
            LIMIT 1
            """,
            (connection_id, direction),
        ).fetchone()
        return _drop_from_row(row) if row else None

    def mark_speed_drop_notified(
        self, event_id: int, notified_at_utc: str
    ) -> bool:
        """Record a notification once; a restart cannot re-notify the same event."""
        cursor = self.connection.execute(
            """
            UPDATE speed_drop_events SET notified_at_utc = ?
            WHERE id = ? AND notified_at_utc IS NULL
            """,
            (notified_at_utc, event_id),
        )
        self.connection.commit()
        return cursor.rowcount > 0

    def delete_speed_drop(self, event_id: int) -> bool:
        """Delete one suspected drop event."""
        cursor = self.connection.execute(
            "DELETE FROM speed_drop_events WHERE id = ?", (event_id,)
        )
        self.connection.commit()
        return cursor.rowcount > 0

    def list_speed_drops(
        self, session_id: int | None = None, connection_id: int | None = None
    ) -> list[SpeedDropEvent]:
        """Return suspected drops filtered by session and/or connection."""
        clauses: list[str] = []
        parameters: list[object] = []
        if session_id is not None:
            clauses.append("session_id = ?")
            parameters.append(session_id)
        if connection_id is not None:
            clauses.append("connection_id = ?")
            parameters.append(connection_id)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        rows = self.connection.execute(
            f"SELECT * FROM speed_drop_events {where} ORDER BY started_at_utc, id",
            parameters,
        ).fetchall()
        return [_drop_from_row(row) for row in rows]

    def update_speed_drop(self, item: SpeedDropEvent) -> SpeedDropEvent:
        """Update a suspected speed drop."""
        if item.id is None:
            raise ValueError("speed drop id is required for update")
        self.connection.execute(
            """
            UPDATE speed_drop_events SET
                session_id = ?, connection_id = ?, direction = ?,
                started_at_utc = ?, ended_at_utc = ?, observed_mbps = ?,
                baseline_mbps = ?, cycle_usage_bytes = ?, link_quality = ?,
                status = ?, notified_at_utc = ?, created_at_utc = ?
            WHERE id = ?
            """,
            (
                item.session_id,
                item.connection_id,
                item.direction,
                item.started_at_utc,
                item.ended_at_utc,
                item.observed_mbps,
                item.baseline_mbps,
                item.cycle_usage_bytes,
                item.link_quality,
                item.status,
                item.notified_at_utc,
                item.created_at_utc,
                item.id,
            ),
        )
        self.connection.commit()
        return item

    # -- usage cycles --------------------------------------------------

    def upsert_usage_cycle(self, item: UsageCycle) -> UsageCycle:
        """Insert or replace the singleton usage cycle."""
        self.connection.execute(
            """
            INSERT INTO usage_cycles (
                id, start_day, anchor_date, reset_at_utc, updated_at_utc
            ) VALUES (1, ?, ?, ?, ?)
            ON CONFLICT(id) DO UPDATE SET
                start_day = excluded.start_day,
                anchor_date = excluded.anchor_date,
                reset_at_utc = excluded.reset_at_utc,
                updated_at_utc = excluded.updated_at_utc
            """,
            (item.start_day, item.anchor_date, item.reset_at_utc, item.updated_at_utc),
        )
        self.connection.commit()
        return item

    def get_usage_cycle(self) -> UsageCycle | None:
        """Return the singleton usage cycle, or None."""
        row = self.connection.execute(
            "SELECT * FROM usage_cycles WHERE id = 1"
        ).fetchone()
        return _cycle_from_row(row) if row else None

    def ensure_usage_cycle(
        self, now_utc: str, tz=None
    ) -> UsageCycle:
        """Return the cycle, creating the first-of-month default when absent."""
        cycle = self.get_usage_cycle()
        if cycle is not None:
            return cycle
        today = to_local(now_utc, tz).date()
        cycle = UsageCycle(
            start_day=1,
            anchor_date=today.replace(day=1).isoformat(),
            updated_at_utc=now_utc,
        )
        return self.upsert_usage_cycle(cycle)

    def set_cycle_start_day(
        self, start_day: int, now_utc: str, tz=None
    ) -> UsageCycle:
        """Change the start day and anchor the cycle at the local change date."""
        if not isinstance(start_day, int) or isinstance(start_day, bool) or not 1 <= start_day <= 31:
            raise ValueError("start_day must be an integer from 1 to 31")
        cycle = self.ensure_usage_cycle(now_utc, tz)
        cycle.start_day = start_day
        cycle.anchor_date = to_local(now_utc, tz).date().isoformat()
        cycle.updated_at_utc = now_utc
        return self.upsert_usage_cycle(cycle)

    def reset_cycle_usage(self, now_utc: str, tz=None) -> UsageCycle:
        """Override the cumulative counter start without deleting sessions."""
        cycle = self.ensure_usage_cycle(now_utc, tz)
        cycle.reset_at_utc = now_utc
        cycle.updated_at_utc = now_utc
        return self.upsert_usage_cycle(cycle)

    def usage_bytes_between(self, start_at_utc: str, end_at_utc: str) -> int:
        """Sum sample deltas over a half-open UTC interval."""
        row = self.connection.execute(
            """
            SELECT COALESCE(SUM(rx_delta_bytes + tx_delta_bytes), 0)
            FROM usage_samples
            WHERE sampled_at_utc >= ? AND sampled_at_utc < ?
            """,
            (start_at_utc, end_at_utc),
        ).fetchone()
        return int(row[0]) if row else 0

    def cycle_start_at_utc(
        self, cycle: UsageCycle, now_utc: str, tz=None
    ) -> str:
        """Return the cumulative-usage start: cycle boundary or later reset."""
        from ..domain.correlation import cycle_start_utc
        from ..domain.units import format_utc

        today = to_local(now_utc, tz).date()
        anchor = date.fromisoformat(cycle.anchor_date)
        start = cycle_start_utc(cycle.start_day, anchor, today, tz)
        if cycle.reset_at_utc is not None:
            reset = parse_utc(cycle.reset_at_utc)
            if reset > start:
                start = reset
        return format_utc(start)

    def cycle_usage_bytes(self, cycle: UsageCycle, now_utc: str, tz=None) -> int:
        """Return cumulative usage since the cycle start or later reset."""
        start = self.cycle_start_at_utc(cycle, now_utc, tz)
        return self.usage_bytes_between(start, now_utc)

    # -- alert rules and events ---------------------------------------

    def insert_alert_rule(self, item: AlertRule) -> AlertRule:
        """Insert an alert rule and set its identifier."""
        cursor = self.connection.execute(
            """
            INSERT INTO alert_rules (
                threshold_bytes, period, enabled, last_notified_period_key,
                metric, created_at_utc, updated_at_utc
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                item.threshold_bytes,
                item.period,
                item.enabled,
                item.last_notified_period_key,
                item.metric,
                item.created_at_utc,
                item.updated_at_utc,
            ),
        )
        self.connection.commit()
        item.id = int(cursor.lastrowid)
        return item

    def get_alert_rule(self, rule_id: int) -> AlertRule | None:
        """Return one alert rule, or None."""
        row = self.connection.execute(
            "SELECT * FROM alert_rules WHERE id = ?", (rule_id,)
        ).fetchone()
        return _alert_rule_from_row(row) if row else None

    def list_alert_rules(self) -> list[AlertRule]:
        """Return all alert rules ordered by identifier."""
        rows = self.connection.execute(
            "SELECT * FROM alert_rules ORDER BY id"
        ).fetchall()
        return [_alert_rule_from_row(row) for row in rows]

    def update_alert_rule(self, item: AlertRule) -> AlertRule:
        """Update an alert rule."""
        if item.id is None:
            raise ValueError("alert rule id is required for update")
        self.connection.execute(
            """
            UPDATE alert_rules SET
                threshold_bytes = ?, period = ?, enabled = ?,
                last_notified_period_key = ?, metric = ?,
                created_at_utc = ?, updated_at_utc = ?
            WHERE id = ?
            """,
            (
                item.threshold_bytes,
                item.period,
                item.enabled,
                item.last_notified_period_key,
                item.metric,
                item.created_at_utc,
                item.updated_at_utc,
                item.id,
            ),
        )
        self.connection.commit()
        return item

    def delete_alert_rule(self, rule_id: int) -> bool:
        """Delete an alert rule and cascade to its events."""
        cursor = self.connection.execute(
            "DELETE FROM alert_rules WHERE id = ?", (rule_id,)
        )
        self.connection.commit()
        return cursor.rowcount > 0

    def insert_alert_event(self, item: AlertEvent) -> AlertEvent:
        """Insert an alert event; uniqueness is enforced by the schema."""
        cursor = self.connection.execute(
            """
            INSERT INTO alert_events (rule_id, fired_at_utc, period_key, usage_bytes)
            VALUES (?, ?, ?, ?)
            """,
            (item.rule_id, item.fired_at_utc, item.period_key, item.usage_bytes),
        )
        self.connection.commit()
        item.id = int(cursor.lastrowid)
        return item

    def list_alert_events(self, rule_id: int | None = None) -> list[AlertEvent]:
        """Return alert events, optionally filtered by rule."""
        if rule_id is None:
            rows = self.connection.execute(
                "SELECT * FROM alert_events ORDER BY fired_at_utc, id"
            ).fetchall()
        else:
            rows = self.connection.execute(
                "SELECT * FROM alert_events WHERE rule_id = ? ORDER BY fired_at_utc, id",
                (rule_id,),
            ).fetchall()
        return [_alert_event_from_row(row) for row in rows]

    def get_alert_event(self, rule_id: int, period_key: str) -> AlertEvent | None:
        """Return the one event for a rule and period, if it fired."""
        row = self.connection.execute(
            "SELECT * FROM alert_events WHERE rule_id = ? AND period_key = ?",
            (rule_id, period_key),
        ).fetchone()
        return _alert_event_from_row(row) if row else None

    def record_alert_fired(
        self,
        rule: AlertRule,
        period_key: str,
        usage_bytes: int,
        fired_at_utc: str,
    ) -> AlertEvent | None:
        """Insert the event and advance ``last_notified_period_key`` atomically.

        Returns None when this rule already fired in the period, so a repeated
        evaluation can never notify twice. Both statements share one transaction.
        """
        if rule.id is None:
            raise ValueError("alert rule id is required to record a fired alert")
        try:
            cursor = self.connection.execute(
                """
                INSERT INTO alert_events (rule_id, fired_at_utc, period_key, usage_bytes)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(rule_id, period_key) DO NOTHING
                """,
                (rule.id, fired_at_utc, period_key, int(usage_bytes)),
            )
            if cursor.rowcount == 0:
                self.connection.commit()
                return None
            event_id = int(cursor.lastrowid)
            self.connection.execute(
                """
                UPDATE alert_rules
                SET last_notified_period_key = ?, updated_at_utc = ?
                WHERE id = ?
                """,
                (period_key, fired_at_utc, rule.id),
            )
            self.connection.commit()
        except Exception:
            self.connection.rollback()
            raise
        rule.last_notified_period_key = period_key
        rule.updated_at_utc = fired_at_utc
        return AlertEvent(
            id=event_id,
            rule_id=rule.id,
            fired_at_utc=fired_at_utc,
            period_key=period_key,
            usage_bytes=int(usage_bytes),
        )

    # -- app settings --------------------------------------------------

    def set_setting(self, key: str, value: str, updated_at_utc: str | None = None) -> AppSetting:
        """Insert or update one key/value setting."""
        timestamp = updated_at_utc or utc_now_iso()
        self.connection.execute(
            """
            INSERT INTO app_settings (key, value, updated_at_utc)
            VALUES (?, ?, ?)
            ON CONFLICT(key) DO UPDATE SET
                value = excluded.value,
                updated_at_utc = excluded.updated_at_utc
            """,
            (key, value, timestamp),
        )
        self.connection.commit()
        return AppSetting(key=key, value=value, updated_at_utc=timestamp)

    def get_setting(self, key: str) -> AppSetting | None:
        """Return one setting, or None."""
        row = self.connection.execute(
            "SELECT * FROM app_settings WHERE key = ?", (key,)
        ).fetchone()
        return _setting_from_row(row) if row else None

    def get_setting_value(self, key: str) -> str | None:
        """Return one setting's value, or None."""
        setting = self.get_setting(key)
        return setting.value if setting else None

    def list_settings(self) -> list[AppSetting]:
        """Return all settings ordered by key."""
        rows = self.connection.execute(
            "SELECT * FROM app_settings ORDER BY key"
        ).fetchall()
        return [_setting_from_row(row) for row in rows]

    def delete_setting(self, key: str) -> bool:
        """Delete one setting."""
        cursor = self.connection.execute(
            "DELETE FROM app_settings WHERE key = ?", (key,)
        )
        self.connection.commit()
        return cursor.rowcount > 0

    # -- hotspot designation ------------------------------------------

    def delete_all_data(self) -> dict[str, int]:
        """Delete every application row, keeping the schema and database file.

        Sessions are removed before connections because of the RESTRICT foreign
        key; child rows cascade. Nothing outside the database is touched.
        """
        tables = (
            "alert_events",
            "alert_rules",
            "usage_cycles",
            "speed_drop_events",
            "speed_baselines",
            "usage_samples",
            "session_checkpoints",
            "session_gaps",
            "sessions",
            "connections",
            "app_settings",
        )
        deleted: dict[str, int] = {}
        try:
            for table in tables:
                cursor = self.connection.execute(f"DELETE FROM {table}")
                deleted[table] = cursor.rowcount
            self.connection.commit()
        except Exception:
            self.connection.rollback()
            raise
        return deleted

    def set_designated_connection(self, connection_id: int) -> AppSetting:
        """Persist the user's explicit hotspot designation."""
        if self.get_connection(connection_id) is None:
            raise ValueError(f"connection {connection_id} does not exist")
        return self.set_setting(SETTING_DESIGNATED_CONNECTION_ID, str(connection_id))

    def get_designated_connection(self) -> Connection | None:
        """Return the persisted designated connection, or None if unset/stale."""
        value = self.get_setting_value(SETTING_DESIGNATED_CONNECTION_ID)
        if value is None:
            return None
        try:
            connection_id = int(value)
        except ValueError:
            return None
        return self.get_connection(connection_id)

    def clear_designated_connection(self) -> bool:
        """Remove the persisted hotspot designation."""
        return self.delete_setting(SETTING_DESIGNATED_CONNECTION_ID)


def initialize_database(
    path: str | os.PathLike[str] | None = None,
) -> Repository:
    """Open the database, apply migrations, and return a repository.

    A missing, unreadable, or corrupt database raises ``DatabaseOpenError`` and is
    never overwritten or deleted here.
    """
    target = default_database_path() if path is None else path
    try:
        connection = open_connection(target)
    except (sqlite3.Error, OSError) as exc:
        raise DatabaseOpenError(
            target,
            f"could not open the local database at {target}: {exc}",
            storage_unavailable=_storage_unavailable(exc),
        ) from exc
    try:
        run_migrations(connection, None if _is_memory_path(target) else target)
    except Exception as exc:
        connection.close()
        raise DatabaseOpenError(
            target,
            f"could not open the local database at {target}: {exc}",
            storage_unavailable=_storage_unavailable(exc),
        ) from exc
    return Repository(connection)


def initialize_database_with_fallback(
    path: str | os.PathLike[str] | None = None,
) -> tuple[Repository, str | None]:
    """Open the database, or continue in memory when storage is unavailable.

    Corrupt or unreadable *data* still raises so recoverable history is never
    discarded. A read-only or full data location returns an in-memory repository
    plus a warning string so monitoring can continue without persisting.
    """
    try:
        return initialize_database(path), None
    except DatabaseOpenError as exc:
        if not exc.storage_unavailable:
            raise
        memory = initialize_database(":memory:")
        return memory, str(exc)


def start_fresh_database(
    path: str | os.PathLike[str], confirmed: bool = False
) -> Repository:
    """Move an unreadable database aside and create a new one after confirmation.

    The old file (and any WAL/SHM sidecars) is preserved under an
    ``.unreadable-<timestamp>`` name; nothing is ever deleted.
    """
    if not confirmed:
        raise FreshStartConfirmationRequired(
            "starting fresh discards the current database; explicit confirmation is required"
        )
    target = Path(path)
    if target.exists():
        timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        backup = target.with_name(f"{target.name}.unreadable-{timestamp}")
        os.replace(target, backup)
        for suffix in ("-wal", "-shm"):
            sidecar = target.with_name(target.name + suffix)
            if sidecar.exists():
                os.replace(sidecar, backup.with_name(backup.name + suffix))
    return initialize_database(target)


# -- row mappers -------------------------------------------------------


def _connection_from_row(row: sqlite3.Row) -> Connection:
    return Connection(
        id=row["id"],
        identity_key=row["identity_key"],
        nm_uuid=row["nm_uuid"],
        ssid=row["ssid"],
        bssid=row["bssid"],
        interface_name=row["interface_name"],
        device_type=row["device_type"],
        display_name=row["display_name"],
        first_seen_at_utc=row["first_seen_at_utc"],
        last_seen_at_utc=row["last_seen_at_utc"],
        created_at_utc=row["created_at_utc"],
        updated_at_utc=row["updated_at_utc"],
    )


def _session_from_row(row: sqlite3.Row) -> Session:
    return Session(
        id=row["id"],
        connection_id=row["connection_id"],
        started_at_utc=row["started_at_utc"],
        ended_at_utc=row["ended_at_utc"],
        duration_seconds=row["duration_seconds"],
        rx_bytes=row["rx_bytes"],
        tx_bytes=row["tx_bytes"],
        state=row["state"],
        recovery_gap_seconds=row["recovery_gap_seconds"],
        created_at_utc=row["created_at_utc"],
        updated_at_utc=row["updated_at_utc"],
    )


def _summary_from_row(row: sqlite3.Row) -> SessionSummary:
    return SessionSummary(
        id=row["id"],
        connection_id=row["connection_id"],
        connection_name=row["connection_name"],
        connection_device_type=row["connection_device_type"],
        started_at_utc=row["started_at_utc"],
        ended_at_utc=row["ended_at_utc"],
        duration_seconds=row["duration_seconds"],
        rx_bytes=row["rx_bytes"],
        tx_bytes=row["tx_bytes"],
        state=row["state"],
        gap_count=row["gap_count"],
        drop_count=row["drop_count"],
        recovery_gap_seconds=row["recovery_gap_seconds"],
    )


def _gap_from_row(row: sqlite3.Row) -> SessionGap:
    return SessionGap(
        id=row["id"],
        session_id=row["session_id"],
        kind=row["kind"],
        started_at_utc=row["started_at_utc"],
        ended_at_utc=row["ended_at_utc"],
        duration_seconds=row["duration_seconds"],
        note=row["note"],
    )


def _checkpoint_from_row(row: sqlite3.Row) -> SessionCheckpoint:
    return SessionCheckpoint(
        session_id=row["session_id"],
        checked_at_utc=row["checked_at_utc"],
        duration_seconds=row["duration_seconds"],
        rx_bytes=row["rx_bytes"],
        tx_bytes=row["tx_bytes"],
        last_sample_at_utc=row["last_sample_at_utc"],
        down_mbps_60s=row["down_mbps_60s"],
        up_mbps_60s=row["up_mbps_60s"],
        link_quality=row["link_quality"],
        connection_available=bool(row["connection_available"]),
    )


def _usage_sample_from_row(row: sqlite3.Row) -> UsageSample:
    return UsageSample(
        id=row["id"],
        session_id=row["session_id"],
        sampled_at_utc=row["sampled_at_utc"],
        interval_seconds=row["interval_seconds"],
        rx_bytes_cumulative=row["rx_bytes_cumulative"],
        tx_bytes_cumulative=row["tx_bytes_cumulative"],
        rx_delta_bytes=row["rx_delta_bytes"],
        tx_delta_bytes=row["tx_delta_bytes"],
        down_mbps=row["down_mbps"],
        up_mbps=row["up_mbps"],
        link_quality=row["link_quality"],
    )


def _baseline_from_row(row: sqlite3.Row) -> SpeedBaseline:
    return SpeedBaseline(
        connection_id=row["connection_id"],
        direction=row["direction"],
        mbps=row["mbps"],
        observation_seconds=row["observation_seconds"],
        sample_count=row["sample_count"],
        established_at_utc=row["established_at_utc"],
        updated_at_utc=row["updated_at_utc"],
    )


def _drop_from_row(row: sqlite3.Row) -> SpeedDropEvent:
    return SpeedDropEvent(
        id=row["id"],
        session_id=row["session_id"],
        connection_id=row["connection_id"],
        direction=row["direction"],
        started_at_utc=row["started_at_utc"],
        ended_at_utc=row["ended_at_utc"],
        observed_mbps=row["observed_mbps"],
        baseline_mbps=row["baseline_mbps"],
        cycle_usage_bytes=row["cycle_usage_bytes"],
        link_quality=row["link_quality"],
        status=row["status"],
        notified_at_utc=row["notified_at_utc"],
        created_at_utc=row["created_at_utc"],
    )


def _cycle_from_row(row: sqlite3.Row) -> UsageCycle:
    return UsageCycle(
        id=row["id"],
        start_day=row["start_day"],
        anchor_date=row["anchor_date"],
        reset_at_utc=row["reset_at_utc"],
        updated_at_utc=row["updated_at_utc"],
    )


def _alert_rule_from_row(row: sqlite3.Row) -> AlertRule:
    return AlertRule(
        id=row["id"],
        threshold_bytes=row["threshold_bytes"],
        period=row["period"],
        enabled=row["enabled"],
        last_notified_period_key=row["last_notified_period_key"],
        created_at_utc=row["created_at_utc"],
        updated_at_utc=row["updated_at_utc"],
        metric=row["metric"],
    )


def _alert_event_from_row(row: sqlite3.Row) -> AlertEvent:
    return AlertEvent(
        id=row["id"],
        rule_id=row["rule_id"],
        fired_at_utc=row["fired_at_utc"],
        period_key=row["period_key"],
        usage_bytes=row["usage_bytes"],
    )


def _setting_from_row(row: sqlite3.Row) -> AppSetting:
    return AppSetting(
        key=row["key"], value=row["value"], updated_at_utc=row["updated_at_utc"]
    )


__all__ = [
    "Repository",
    "IdentityError",
    "IdentityMatch",
    "ConnectionConfirmationRequired",
    "normalize_nm_uuid",
    "normalize_bssid",
    "encode_identity_component",
    "identity_candidates",
    "compute_identity_key",
    "is_provisional_identity",
    "open_connection",
    "initialize_database",
    "utc_now_iso",
]
