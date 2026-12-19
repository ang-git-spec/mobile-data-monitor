# Contract: CSV Export

**Feature**: `specs/001-mobile-data-usage-monitor`
**Type**: User-facing file output
**Provider**: `services/export_service.py`
**Consumer**: User and spreadsheet application

## Purpose

Export session statistics from the current filter or the complete history to a CSV file without
modifying stored data. The export must be readable in common spreadsheet applications and must
not leave partial files on failure.

## Export modes

| Mode | Rows | Value semantics |
|------|------|-----------------|
| Filtered statistics | One row per session with at least one recorded sample inside the selected day/week/month | `downloaded_<unit>`, `uploaded_<unit>`, `total_<unit>`, and duration are **period-attributed** values for that session inside the selected period |
| Full history | Every saved session, in reverse chronological order | `downloaded_<unit>`, `uploaded_<unit>`, `total_<unit>`, and duration are **whole-session** values |

Both modes use the same column schema so a user can combine files safely. The `scope` column
records `period` for filtered rows and `session` for full-history rows. The `period_key` column
records `day:YYYY-MM-DD`, `week:YYYY-Www`, or `month:YYYY-MM` for filtered rows and is empty for
full-history rows. A custom History date/time range uses `range:<from>_<to>` (local, minute
precision; `beginning`/`now` for open ends).

Volume columns follow the configured display unit: `GB` (default) uses `_gb`, `MB` uses `_mb`,
and `KB` uses `_kb`, and the values are expressed in that decimal unit. The default output is
unchanged for existing consumers. Filtered exports also honor the active History connection
filter; full-history exports ignore filters.

For filtered exports, each row is derived from the samples attributed to the selected period. A
session wholly inside the period therefore has period values equal to its whole-session values; a
session crossing a boundary exports only its in-period portion. Summing filtered rows equals the
period totals shown in the app. No separate summary row is written because it would break the
uniform tabular schema.

Open sessions (`active` or `interrupted`) are included as read-only snapshots. Their
`ended_at_local` value is empty and their duration/totals are the values at export time.

## File naming

Default name:

```text
mobile-data-monitor-sessions-20261214-162355.csv
```

The timestamp is local time at export start. The user may choose another name and directory
through the native GTK file dialog.

## Encoding and format

- Encoding: UTF-8 with BOM (`utf-8-sig`) so Excel and LibreOffice detect UTF-8 correctly.
- Delimiter: comma.
- Line ending: `\n`.
- Header row: present, human-readable, with units.
- Decimal separator: `.` (dot), independent of locale, to keep the file machine-readable.
- Timestamps: local time in ISO 8601 with UTC offset, for example
  `2026-12-14T16:23:55-04:00`.
- No formulas, no cell formatting, no merged cells, no embedded objects.

## Columns

| Header | Type | Example | Notes |
|--------|------|---------|-------|
| `scope` | text | `period` | `period` for filtered rows, `session` for full-history rows |
| `period_key` | text | `day:2026-12-14` | `day:YYYY-MM-DD`, `week:YYYY-Www`, or `month:YYYY-MM`; empty for full history |
| `session_id` | integer | `42` | Local database identifier |
| `started_at_local` | ISO 8601 with offset | `2026-12-14T16:00:00-04:00` | Session start |
| `ended_at_local` | ISO 8601 with offset or empty | `2026-12-14T18:30:00-04:00` | Session end; empty for `active`/`interrupted` |
| `duration_hhmmss` | `HH:MM:SS` | `02:30:00` | Duration for the exported scope, excluding recovery gaps |
| `duration_seconds` | integer | `9000` | Same duration in seconds |
| `downloaded_gb` / `_mb` / `_kb` | decimal, 3 places | `1.234` | Volume in the configured decimal unit (GB = 1,000,000,000; MB = 1,000,000; KB = 1,000 bytes) for the exported scope |
| `uploaded_gb` / `_mb` / `_kb` | decimal, 3 places | `0.056` | Same unit as `downloaded_*` for the exported scope |
| `total_gb` / `_mb` / `_kb` | decimal, 3 places | `1.290` | Downloaded + uploaded in the same unit for the exported scope |
| `connection_name` | text | `Pixel Hotspot` | Saved display name |
| `connection_type` | text | `wifi` | `wifi`, `ethernet`, or `other` |
| `status` | text | `completed` | `active`, `interrupted`, `completed`, or `recovered` |
| `recovery_gap_seconds` | integer | `120` | Recovery gaps in the exported scope, excluded from duration |
| `suspected_drop_count` | integer | `2` | Suspected speed-drop events whose `started_at_utc` falls in the exported scope |

Timestamps and connection identity remain whole-session values in both modes; only duration and
usage values are period-attributed for filtered rows. For filtered exports, an event is counted
when its `started_at_utc` falls inside the selected period, and `recovery_gap_seconds` is the
portion of recovery gaps inside that period. Values MUST match the values shown in the app for the
same session and scope, using the same rounding. For filtered exports, the period-attributed row
values sum to the statistics view's period totals; the session detail view continues to show
whole-session values. Full-history rows match the whole-session detail view exactly. Filtered rows
use period-attributed values; full-history rows use whole-session values.

## Writing behavior

1. Ask for the destination path through the native GTK file chooser.
2. If the file exists, require explicit overwrite confirmation.
3. Create a temporary file in the same directory (same filesystem) with restrictive
   permissions.
4. Stream rows through the standard-library `csv` writer.
5. Flush and `fsync` the temporary file.
6. Atomically replace the destination with `os.replace`.
7. On any failure, delete the temporary file and report the error; never leave a partial CSV.
8. Never modify or delete session data during export.

## Failure modes

| Condition | Required behavior |
|-----------|-------------------|
| Destination not writable | Show the path and the OS error; no temporary file remains |
| Disk full | Delete the temporary file; report that no export was written |
| File open in another application | Report the locked/unwritable path clearly |
| No rows match the filter | Offer to export an empty file with headers, or cancel; do not create a malformed file |
| Export interrupted | Destination remains unchanged; temporary file removed |
| Very large history | Stream rows; keep memory bounded; report progress if the operation exceeds one second |

## Privacy

The CSV contains only locally measured session metadata and totals. It contains no packet
payload, addresses, ports, DNS names, or device identifiers beyond the saved connection name.
The app never uploads or shares the file.

## Test contract

Automated tests verify:

- exact header order and unit labels,
- UTF-8 BOM and comma delimiter,
- correct conversion from bytes to the configured decimal unit (GB by default) and
  duration formatting,
- filtered period-attributed versus full-history whole-session row selection,
- filtered rows for a session crossing midnight sum to the selected period total,
- all session states (`active`, `interrupted`, `completed`, `recovered`) are exported with the
  correct status and empty end timestamp for open sessions,
- `scope` and `period_key` values are correct for both modes,
- overwrite confirmation is required,
- atomic replacement and cleanup on simulated write failure,
- no database mutation.
