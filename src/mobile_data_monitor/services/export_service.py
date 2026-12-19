"""Atomic, offline CSV export for filtered statistics and full session history.

Export files follow ``specs/001-mobile-data-usage-monitor/contracts/csv-export.md``:
UTF-8 with BOM, comma delimiter, ``\\n`` line endings, a fixed human-readable header,
local ISO 8601 timestamps, decimal GB (3 places), and ``HH:MM:SS`` durations. Rows are
streamed to a same-directory temporary file, flushed and fsynced, then atomically
replaced into place. A failure removes the temporary file and leaves any existing
destination untouched. Stored data is only read, never modified.
"""

from __future__ import annotations

import csv
import os
import tempfile
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from ..domain.models import PeriodSessionRow, SessionSummary
from ..domain.periods import Period
from ..domain.units import (
    DEFAULT_VOLUME_UNIT,
    bytes_in_unit,
    format_duration,
    format_local_iso,
    local_timezone,
    normalize_volume_unit,
    parse_utc,
    resolve_timezone,
)

CSV_HEADERS: tuple[str, ...] = (
    "scope",
    "period_key",
    "session_id",
    "started_at_local",
    "ended_at_local",
    "duration_hhmmss",
    "duration_seconds",
    "downloaded_gb",
    "uploaded_gb",
    "total_gb",
    "connection_name",
    "connection_type",
    "status",
    "recovery_gap_seconds",
    "suspected_drop_count",
)

PROGRESS_ROW_INTERVAL = 50


def csv_headers(volume_unit: str = DEFAULT_VOLUME_UNIT) -> tuple[str, ...]:
    """Return the header row with the volume column suffix in the selected unit."""
    suffix = normalize_volume_unit(volume_unit).lower()
    return tuple(
        header.replace("_gb", f"_{suffix}") for header in CSV_HEADERS
    )


class ExportError(RuntimeError):
    """Base class for export failures that should be reported to the user."""


class ExportDestinationExists(ExportError):
    """Raised when the destination exists and explicit overwrite was not granted."""


class ExportCancelled(ExportError):
    """Raised when a progress or cancellation callback stops the export."""


@dataclass(frozen=True)
class ExportResult:
    """Outcome of one completed CSV export."""

    path: Path
    row_count: int
    scope: str

    @property
    def empty(self) -> bool:
        """Return True when only the header row was written."""
        return self.row_count == 0


class ExportService:
    """Read-only repository exporter for filtered statistics and full history."""

    def __init__(self, repository, tz=None, volume_unit: str = DEFAULT_VOLUME_UNIT) -> None:
        self.repository = repository
        self.tz = resolve_timezone(tz or local_timezone())
        self.volume_unit = normalize_volume_unit(volume_unit)

    def set_volume_unit(self, volume_unit: str) -> None:
        """Change the exported volume unit; headers and values follow it."""
        self.volume_unit = normalize_volume_unit(volume_unit)

    # -- naming --------------------------------------------------------

    def default_filename(self, now: datetime | str | None = None) -> str:
        """Return the default CSV filename using local time at export start."""
        if now is None:
            instant = datetime.now(timezone.utc)
        elif isinstance(now, str):
            instant = parse_utc(now)
        else:
            instant = now
            if instant.tzinfo is None:
                instant = instant.replace(tzinfo=timezone.utc)
            instant = instant.astimezone(timezone.utc)
        local = instant.astimezone(self.tz)
        return f"mobile-data-monitor-sessions-{local:%Y%m%d-%H%M%S}.csv"

    # -- row iteration ------------------------------------------------

    def iter_filtered_rows(self, period: Period, connection_id: int | None = None):
        """Yield CSV rows for one local period using period-attributed values."""
        yield from self.iter_rows_between(
            period.start_utc_iso,
            period.end_utc_iso,
            connection_id=connection_id,
            period_key=period.key,
        )

    def iter_rows_between(
        self,
        start_at_utc: str | None = None,
        end_at_utc: str | None = None,
        connection_id: int | None = None,
        period_key: str = "",
    ):
        """Yield period-scope rows for a UTC window and optional connection."""
        for row in self.repository.list_session_rows_between(
            start_at_utc, end_at_utc, connection_id=connection_id
        ):
            yield self._filtered_row(row, period_key)

    def iter_history_rows(self):
        """Yield CSV rows for every saved session using whole-session values."""
        for summary in self.repository.iter_session_summaries():
            yield self._history_row(summary)

    def _filtered_row(self, row: PeriodSessionRow, period_key: str) -> tuple[object, ...]:
        return self._values(
            scope="period",
            period_key=period_key,
            session_id=row.session_id,
            started_at_utc=row.started_at_utc,
            ended_at_utc=row.ended_at_utc,
            duration_seconds=row.duration_seconds,
            rx_bytes=row.rx_bytes,
            tx_bytes=row.tx_bytes,
            connection_name=row.connection_name,
            connection_type=row.connection_device_type,
            status=row.state,
            recovery_gap_seconds=row.recovery_gap_seconds,
            drop_count=row.drop_count,
        )

    def _history_row(self, summary: SessionSummary) -> tuple[object, ...]:
        return self._values(
            scope="session",
            period_key="",
            session_id=summary.id,
            started_at_utc=summary.started_at_utc,
            ended_at_utc=summary.ended_at_utc,
            duration_seconds=summary.duration_seconds,
            rx_bytes=summary.rx_bytes,
            tx_bytes=summary.tx_bytes,
            connection_name=summary.connection_name,
            connection_type=summary.connection_device_type,
            status=summary.state,
            recovery_gap_seconds=summary.recovery_gap_seconds,
            drop_count=summary.drop_count,
        )

    def _values(
        self,
        *,
        scope: str,
        period_key: str,
        session_id: int,
        started_at_utc: str,
        ended_at_utc: str | None,
        duration_seconds: int,
        rx_bytes: int,
        tx_bytes: int,
        connection_name: str,
        connection_type: str,
        status: str,
        recovery_gap_seconds: int,
        drop_count: int,
    ) -> tuple[object, ...]:
        return (
            scope,
            period_key,
            int(session_id),
            format_local_iso(started_at_utc, self.tz),
            format_local_iso(ended_at_utc, self.tz) if ended_at_utc else "",
            format_duration(duration_seconds),
            int(duration_seconds),
            f"{bytes_in_unit(int(rx_bytes), self.volume_unit):.3f}",
            f"{bytes_in_unit(int(tx_bytes), self.volume_unit):.3f}",
            f"{bytes_in_unit(int(rx_bytes + tx_bytes), self.volume_unit):.3f}",
            connection_name,
            connection_type,
            status,
            int(recovery_gap_seconds),
            int(drop_count),
        )

    # -- export write --------------------------------------------------

    def export(
        self,
        destination: str | os.PathLike[str],
        *,
        period: Period | None = None,
        overwrite: bool = False,
        progress=None,
        cancel=None,
        connection_id: int | None = None,
        start_at_utc: str | None = None,
        end_at_utc: str | None = None,
        period_key: str | None = None,
    ) -> ExportResult:
        """Write filtered or full-history rows atomically.

        A ``period`` (optionally narrowed by ``connection_id``) or explicit
        ``start_at_utc``/``end_at_utc`` bounds produce period-scope rows. With no
        period and no bounds, every saved session is exported regardless of
        ``connection_id``.
        """
        target = Path(destination)
        if target.exists() and not overwrite:
            raise ExportDestinationExists(
                f"destination already exists: {target}"
            )
        if target.is_dir():
            raise ExportError(f"destination is a directory: {target}")

        parent = target.parent if str(target.parent) else Path(".")
        filtered = period is not None or start_at_utc is not None or end_at_utc is not None
        scope = "period" if filtered else "session"
        temp_path: Path | None = None
        created = False
        try:
            fd, temp_name = tempfile.mkstemp(
                prefix=f".{target.name}.",
                suffix=".tmp",
                dir=str(parent),
            )
            temp_path = Path(temp_name)
            created = True
            try:
                os.chmod(temp_path, 0o600)
            except OSError:  # pragma: no cover - best-effort hardening
                pass

            row_count = 0
            with os.fdopen(fd, "w", encoding="utf-8-sig", newline="") as handle:
                writer = csv.writer(
                    handle, delimiter=",", lineterminator="\n"
                )
                writer.writerow(csv_headers(self.volume_unit))
                if filtered:
                    window_start = (
                        start_at_utc
                        if start_at_utc is not None
                        else (period.start_utc_iso if period is not None else None)
                    )
                    window_end = (
                        end_at_utc
                        if end_at_utc is not None
                        else (period.end_utc_iso if period is not None else None)
                    )
                    key = (
                        period_key
                        if period_key is not None
                        else (period.key if period is not None else "")
                    )
                    source = self.iter_rows_between(
                        window_start,
                        window_end,
                        connection_id=connection_id,
                        period_key=key,
                    )
                else:
                    source = self.iter_history_rows()
                for values in source:
                    if cancel is not None and cancel():
                        raise ExportCancelled("export cancelled")
                    writer.writerow(values)
                    row_count += 1
                    if (
                        progress is not None
                        and row_count % PROGRESS_ROW_INTERVAL == 0
                    ):
                        if progress(row_count) is False:
                            raise ExportCancelled("export cancelled")
                if progress is not None:
                    if progress(row_count) is False:
                        raise ExportCancelled("export cancelled")
                handle.flush()
                os.fsync(handle.fileno())

            os.replace(temp_path, target)
            created = False
            temp_path = None
            return ExportResult(path=target, row_count=row_count, scope=scope)
        except (ExportDestinationExists, ExportCancelled):
            raise
        except OSError as exc:
            raise ExportError(f"could not export to {target}: {exc}") from exc
        except ExportError:
            raise
        finally:
            if created and temp_path is not None:
                try:
                    temp_path.unlink(missing_ok=True)
                except OSError:  # pragma: no cover - best-effort cleanup
                    pass


__all__ = [
    "CSV_HEADERS",
    "csv_headers",
    "PROGRESS_ROW_INTERVAL",
    "ExportError",
    "ExportDestinationExists",
    "ExportCancelled",
    "ExportResult",
    "ExportService",
]
