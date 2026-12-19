# CSV Export

Mobile Data Monitor exports session records to a standard comma-separated file without
modifying stored data or using the network. The export follows
`specs/001-mobile-data-usage-monitor/contracts/csv-export.md`.

## Modes

| Mode | How to start | Rows | Value semantics |
|------|--------------|------|-----------------|
| Filtered statistics | **Export period CSV** in the History statistics panel | One row per session with at least one recorded sample inside the selected day, ISO week, or month | `downloaded_gb`, `uploaded_gb`, `total_gb`, `duration_*`, `recovery_gap_seconds`, and `suspected_drop_count` are attributed to the selected period |
| Full history | **Export full history CSV** in the History panel | Every saved session, newest first | Usage, duration, recovery gaps, and drop count are whole-session values |

Both modes share the same column schema, so files can be combined safely. Filtered rows sum to
the totals shown in the statistics panel. Full-history rows match the whole-session detail
view. A filtered export does not include a separate totals row because that would break the
uniform tabular schema.

## `scope` and `period_key`

- `scope` is `period` for filtered rows and `session` for full-history rows.
- `period_key` is one of `day:YYYY-MM-DD`, `week:YYYY-Www` (ISO week, Monday start), or
  `month:YYYY-MM` for filtered rows. A custom History date/time range uses
  `range:<from>_<to>` (local, minute precision; `beginning`/`now` for open ends). It is
  empty for full-history rows.
- The filtered export honors the active History connection filter, and a custom date/time
  range replaces the selected period bounds. Full-history exports ignore both.
- Periods use the user's local time zone resolved through `zoneinfo`. Timestamps are local
  ISO 8601 values with their UTC offset, for example `2026-12-14T16:23:55-04:00`.
- Usage is attributed to the local period containing each 60-second sample timestamp, so a
  session crossing midnight exports only its in-period portion. Boundary accuracy is bounded
  by the 60-second sample interval.

## Columns

The header row is always present, in this exact order:

| Header | Type | Example | Meaning |
|--------|------|---------|---------|
| `scope` | text | `period` | `period` or `session` |
| `period_key` | text | `day:2026-12-14` | Selected local period key; empty for full history |
| `session_id` | integer | `42` | Local database identifier |
| `started_at_local` | ISO 8601 with offset | `2026-12-14T16:00:00-04:00` | Session start (whole-session value) |
| `ended_at_local` | ISO 8601 with offset or empty | `2026-12-14T18:30:00-04:00` | Session end; empty for open sessions |
| `duration_hhmmss` | `HH:MM:SS` | `02:30:00` | Duration for the exported scope, excluding recovery gaps |
| `duration_seconds` | integer | `9000` | Same duration in seconds |
| `downloaded_gb` / `_mb` / `_kb` | decimal, 3 places | `1.234` | Volume in the configured decimal unit (GB = 1,000,000,000; MB = 1,000,000; KB = 1,000 bytes) for the scope |
| `uploaded_gb` / `_mb` / `_kb` | decimal, 3 places | `0.056` | Same unit as `downloaded_*` for the scope |
| `total_gb` / `_mb` / `_kb` | decimal, 3 places | `1.290` | Downloaded plus uploaded in the same unit for the scope |
| `connection_name` | text | `Pixel Hotspot` | Saved connection display name |
| `connection_type` | text | `wifi` | `wifi`, `ethernet`, or `other` |
| `status` | text | `completed` | Session lifecycle state |
| `recovery_gap_seconds` | integer | `120` | Recovery-gap overlap in the scope; excluded from duration |
| `suspected_drop_count` | integer | `2` | Suspected speed-drop events whose `started_at_utc` is in the scope |

### Session states

Every state is exported with the value stored in the `sessions.state` column:

- `active` — currently monitoring; `ended_at_local` is empty.
- `interrupted` — open session awaiting recovery; `ended_at_local` is empty.
- `completed` — cleanly stopped session; `ended_at_local` is populated.
- `recovered` — session finalized after an interruption; `ended_at_local` is populated.

Open sessions are read-only snapshots; their exported duration and totals are the persisted
values at export time.

### Attribution details

- Downloaded and uploaded bytes come from `usage_samples.rx_delta_bytes` and
  `tx_delta_bytes` where `sampled_at_utc` falls inside the selected period.
- Duration is the session interval intersected with the period, minus recovery-gap overlap.
  Connection and suspend gaps remain part of duration; only `recovery` gaps are excluded.
- Filtered `recovery_gap_seconds` is the portion of recovery gaps inside the selected period.
- Drop events are counted when `speed_drop_events.started_at_utc` falls inside the period.
- Timestamps and connection identity remain whole-session values in both modes; only
  duration and usage values are period-attributed.
- Decimal values use a dot decimal separator independent of locale and three decimal places
  for both modes.
- Volume columns follow the configured display unit (`GB`, `MB`, or `KB`, default `GB`):
  the header suffix changes with it (`downloaded_gb`/`downloaded_mb`/`downloaded_kb`, and
  likewise `uploaded_*` and `total_*`) and values are expressed in that decimal unit. The
  default `GB` output is unchanged for existing consumers.

## File format and naming

- Default filename: `mobile-data-monitor-sessions-YYYYMMDD-HHMMSS.csv`, using local time at
  export start. The user chooses the final name and directory in the native GTK save dialog.
- Encoding: UTF-8 with BOM (`utf-8-sig`) so spreadsheet applications detect UTF-8 correctly.
- Delimiter: comma. Line ending: `\n`. Decimal separator: `.`.
- No formulas, cell formatting, merged cells, or embedded objects.
- A period with no matching rows still produces a valid header-only file if the user confirms
  the export.

## Writing behavior and failure handling

1. The native GTK file chooser asks for the destination path.
2. If the destination already exists, an explicit in-app overwrite confirmation is required.
   Cancelling leaves the existing file untouched.
3. Rows are streamed to a temporary file in the same directory with restrictive permissions
   (`0600`).
4. The temporary file is flushed and `fsync`ed, then atomically moved into place with
   `os.replace`.
5. On any failure or cancellation, the temporary file is removed and the destination remains
   unchanged; the UI reports the destination path and the error.
6. Large exports report progress and provide a Cancel action; cancellation performs the same
   cleanup as a failure.
7. Export never modifies or deletes session data.

Common failures reported to the user include a non-writable directory (with the OS error), a
full disk, a destination locked by another application, and an interrupted export. A period
with no matching rows offers a valid header-only file or allows cancelling.

## Privacy

The CSV contains only locally measured session metadata and totals: no packet payload,
addresses, ports, DNS names, or device identifiers beyond the saved connection name. Nothing
is uploaded or shared; export works entirely offline.
