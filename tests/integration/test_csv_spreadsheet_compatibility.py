"""CSV spreadsheet compatibility with the parsers available here (T168, SC-007).

No GUI spreadsheet (LibreOffice Calc, GNOME Numeric) and no third-party parser
(pandas/openpyxl) is installed in this environment, so the exported files are
validated with Python's standard ``csv`` module using the Excel dialect, dialect
sniffing, and strict structural/numeric checks. This is recorded in
``docs/validation-results.md``.
"""

from __future__ import annotations

import csv
import io
from decimal import Decimal
from pathlib import Path
from zoneinfo import ZoneInfo

from fakes import make_connection, make_session

from mobile_data_monitor.domain.models import UsageSample
from mobile_data_monitor.services.export_service import CSV_HEADERS, ExportService

TZ = ZoneInfo("America/New_York")
NUMERIC_COLUMNS = (
    6, 7, 8, 9, 13, 14
)  # duration_seconds, downloaded, uploaded, total, recovery gap, drops


def _seed(repository) -> None:
    names = ("eucalipto", "MERKABAH 1", "Phone, hotspot", "Телефон")
    for index, name in enumerate(names):
        connection = repository.insert_connection(
            make_connection(
                id=None,
                identity_key=f"uuid:unit{index}|ssid:{name}",
                nm_uuid=f"00000000-0000-0000-0000-00000000000{index}",
                ssid=name,
                display_name=name,
            )
        )
        session = repository.insert_session(
            make_session(
                id=None,
                connection_id=connection.id,
                state="completed",
                started_at_utc=f"2026-12-14T1{index}:00:00Z",
                ended_at_utc=f"2026-12-14T1{index}:30:00Z",
                created_at_utc=f"2026-12-14T1{index}:00:00Z",
                updated_at_utc=f"2026-12-14T1{index}:30:00Z",
                duration_seconds=1_800,
                rx_bytes=(index + 1) * 1_234_000_000,
                tx_bytes=(index + 1) * 56_000_000,
            )
        )
        repository.insert_usage_sample(
            UsageSample(
                session_id=session.id,
                sampled_at_utc=f"2026-12-14T1{index}:30:00Z",
                interval_seconds=60,
                rx_bytes_cumulative=(index + 1) * 1_234_000_000,
                tx_bytes_cumulative=(index + 1) * 56_000_000,
                rx_delta_bytes=(index + 1) * 1_234_000_000,
                tx_delta_bytes=(index + 1) * 56_000_000,
                down_mbps=10.0,
                up_mbps=1.0,
            )
        )


def _export(repository, tmp_path: Path, unit: str) -> list[dict[str, str]]:
    destination = tmp_path / f"export-{unit.lower()}.csv"
    ExportService(repository, tz=TZ, volume_unit=unit).export(destination)
    raw = destination.read_bytes()
    assert raw.startswith(b"\xef\xbb\xbf"), "Excel needs the UTF-8 BOM"
    assert b"\x00" not in raw
    text = raw.decode("utf-8-sig")
    assert "\r\n" not in text, "the contract fixes LF line endings"

    dialect = csv.Sniffer().sniff(text[:2048])
    assert dialect.delimiter == ","
    assert csv.Sniffer().has_header(text[:2048]) is True

    reader = csv.reader(io.StringIO(text), dialect=csv.excel)
    rows = list(reader)
    assert tuple(rows[0]) == CSV_HEADERS or rows[0][7:10] == [
        f"downloaded_{unit.lower()}",
        f"uploaded_{unit.lower()}",
        f"total_{unit.lower()}",
    ]
    for row in rows:
        assert len(row) == len(CSV_HEADERS)
    for row in rows[1:]:
        for index in NUMERIC_COLUMNS:
            Decimal(row[index])
        for cell in row:
            assert not cell.startswith(("=", "+", "@")), "no spreadsheet formulas"
    return [dict(zip(rows[0], row)) for row in rows[1:]]


def test_exported_csv_parses_with_the_excel_dialect_in_gb_mb_and_kb(
    repository, tmp_path
) -> None:
    _seed(repository)
    gigabytes = _export(repository, tmp_path, "GB")
    megabytes = _export(repository, tmp_path, "MB")
    kilobytes = _export(repository, tmp_path, "KB")

    assert len(gigabytes) == len(megabytes) == len(kilobytes) == 4
    # Quoted connection names (comma and non-ASCII) survive a spreadsheet parse.
    names = {row["connection_name"] for row in gigabytes}
    assert names == {"eucalipto", "MERKABAH 1", "Phone, hotspot", "Телефон"}

    by_id_gb = {row["session_id"]: row for row in gigabytes}
    by_id_mb = {row["session_id"]: row for row in megabytes}
    by_id_kb = {row["session_id"]: row for row in kilobytes}
    for session_id, gb_row in by_id_gb.items():
        mb_row = by_id_mb[session_id]
        kb_row = by_id_kb[session_id]
        assert Decimal(mb_row["downloaded_mb"]) == Decimal(
            gb_row["downloaded_gb"]
        ) * 1000
        assert Decimal(kb_row["downloaded_kb"]) == Decimal(
            gb_row["downloaded_gb"]
        ) * 1_000_000
        assert Decimal(gb_row["total_gb"]) == Decimal(
            gb_row["downloaded_gb"]
        ) + Decimal(gb_row["uploaded_gb"])
