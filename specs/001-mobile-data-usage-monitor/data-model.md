# Phase 1 Data Model: Mobile Data Monitor

**Feature**: `specs/001-mobile-data-usage-monitor`
**Date**: 2026-12-14
**Store**: SQLite 3 via Python standard-library `sqlite3`
**Location**: `$XDG_DATA_HOME/mobile-data-monitor/mobile-data-monitor.sqlite3`
(`~/.local/share/mobile-data-monitor/` fallback)
**Schema version**: 2 (`PRAGMA user_version`); version 2 adds `alert_rules.metric`

## Conventions

- Timestamps are ISO 8601 UTC strings ending in `Z`, for example `2026-12-14T16:00:00Z`.
  Display converts to the system local time zone.
- Byte quantities are non-negative SQLite `INTEGER` values (64-bit).
- Speeds are non-negative SQLite `REAL` values in decimal Mbps.
- Durations are non-negative integer seconds.
- Booleans are `INTEGER` 0/1 with `CHECK` constraints.
- Enumerations use `TEXT` plus `CHECK` constraints so invalid states cannot be stored.
- Foreign keys are enabled on every connection (`PRAGMA foreign_keys = ON`).
- All writes are short transactions; the app owns the only writer.
- Deleting a session cascades to its samples, gaps, checkpoint, and drop events. Connections
  with existing sessions cannot be deleted.

## Entity relationship overview

```text
connections 1 ─── * sessions 1 ─── * usage_samples
     │                  │
     │                  ├── * session_gaps
     │                  ├── 1 session_checkpoints
     │                  └── * speed_drop_events
     │
     ├── * speed_baselines (one row per direction)
     │
     └── * speed_drop_events

usage_cycles (singleton)      alert_rules 1 ─── * alert_events
app_settings (key/value)
```

## Tables

### `connections`

A network connection the user has seen and possibly designated as the monitored hotspot.

| Column | Type | Constraints | Notes |
|--------|------|-------------|-------|
| `id` | INTEGER | PK AUTOINCREMENT | Internal identifier |
| `identity_key` | TEXT | NOT NULL, UNIQUE | Stable composite identity for reconnect matching |
| `nm_uuid` | TEXT | NULL | NetworkManager connection UUID |
| `ssid` | TEXT | NULL | Decoded Wi-Fi SSID, absent for wired |
| `bssid` | TEXT | NULL | Access-point MAC address, absent for wired |
| `interface_name` | TEXT | NULL | Kernel interface name at last observation |
| `device_type` | TEXT | NOT NULL, CHECK (`device_type` IN ('wifi','ethernet','other')) | Type reported by NetworkManager |
| `display_name` | TEXT | NOT NULL | Human-readable label shown in the UI |
| `first_seen_at_utc` | TEXT | NOT NULL | First observation |
| `last_seen_at_utc` | TEXT | NOT NULL | Most recent observation |
| `created_at_utc` | TEXT | NOT NULL | Row creation |
| `updated_at_utc` | TEXT | NOT NULL | Row update |

**Identity rule**: `identity_key` is a deterministic, normalized composite key. Normalize
`nm_uuid` to lowercase; keep `ssid` as the exact decoded UTF-8 string without case folding;
normalize `bssid` to uppercase colon-separated hex. Percent-encode `%`, `|`, and `:` inside `ssid`
and `display_name` before composition so delimiters cannot create collisions. Compose the key in
this order:
1. `uuid:<nm_uuid>|ssid:<ssid>` when both are present.
2. `ssid:<ssid>|bssid:<bssid>` when the UUID is absent and both SSID and BSSID are present.
3. `uuid:<nm_uuid>|type:<device_type>` for wired/other connections when the UUID is present and
   the SSID is absent.
4. `type:<device_type>|name:<display_name>` when no UUID, SSID, or BSSID is available; this key
   is provisional and MUST require explicit user confirmation before counting.

Null components are omitted, never represented as empty strings. If normalization yields multiple
candidates, an ambiguous match, or a provisional-key collision, do not merge them; require
explicit user confirmation and create a distinct confirmed row. Interface name is metadata only and
is never part of the identity.

**Indexes**: unique `identity_key`; non-unique `(ssid, bssid)`; non-unique `nm_uuid`.

### `sessions`

One user-started monitoring interval.

| Column | Type | Constraints | Notes |
|--------|------|-------------|-------|
| `id` | INTEGER | PK AUTOINCREMENT | Internal identifier |
| `connection_id` | INTEGER | NOT NULL, FK `connections(id)` ON DELETE RESTRICT | Monitored connection |
| `started_at_utc` | TEXT | NOT NULL | Start timestamp |
| `ended_at_utc` | TEXT | NULL | End timestamp; NULL while open |
| `duration_seconds` | INTEGER | NOT NULL DEFAULT 0, CHECK >= 0 | Open/accumulated duration |
| `rx_bytes` | INTEGER | NOT NULL DEFAULT 0, CHECK >= 0 | Downloaded bytes |
| `tx_bytes` | INTEGER | NOT NULL DEFAULT 0, CHECK >= 0 | Uploaded bytes |
| `state` | TEXT | NOT NULL, CHECK (`state` IN ('active','interrupted','completed','recovered')) | Lifecycle state |
| `recovery_gap_seconds` | INTEGER | NOT NULL DEFAULT 0, CHECK >= 0 | Sum of recovery gaps excluded from duration |
| `created_at_utc` | TEXT | NOT NULL | Row creation |
| `updated_at_utc` | TEXT | NOT NULL | Row update |

**State constraints**:
- `active` and `interrupted`: `ended_at_utc` MUST be NULL.
- `completed` and `recovered`: `ended_at_utc` MUST NOT be NULL.
- At most one open session (`active` or `interrupted`) may exist at a time.
- `duration_seconds` excludes `recovery` gaps only. Connection outages and suspend periods are
  visible as gaps but remain part of session duration, matching the clarified specification.

**Indexes**: partial unique index on `state` where `state IN ('active','interrupted')`;
non-unique `(started_at_utc DESC)`; non-unique `(connection_id, started_at_utc)`.

### `session_gaps`

Visible intervals where measurement was not continuous.

| Column | Type | Constraints | Notes |
|--------|------|-------------|-------|
| `id` | INTEGER | PK AUTOINCREMENT | Internal identifier |
| `session_id` | INTEGER | NOT NULL, FK `sessions(id)` ON DELETE CASCADE | Owning session |
| `kind` | TEXT | NOT NULL, CHECK (`kind` IN ('recovery','connection','suspend','counter_reset')) | Cause |
| `started_at_utc` | TEXT | NOT NULL | Gap start |
| `ended_at_utc` | TEXT | NOT NULL | Gap end; equal to start for a reset event |
| `duration_seconds` | INTEGER | NOT NULL, CHECK >= 0 | Gap length |
| `note` | TEXT | NULL | Short local diagnostic, no payload data |

**Validation**: `ended_at_utc` MUST be greater than or equal to `started_at_utc`; duration MUST
match the timestamp difference within one second. `recovery` gaps are added to
`recovery_gap_seconds` and excluded from session duration; the other kinds are informational.

**Index**: `(session_id, started_at_utc)`.

### `session_checkpoints`

The single durable recovery point for the currently open session.

| Column | Type | Constraints | Notes |
|--------|------|-------------|-------|
| `session_id` | INTEGER | PK, FK `sessions(id)` ON DELETE CASCADE | One row per open session |
| `checked_at_utc` | TEXT | NOT NULL | Time of checkpoint write |
| `duration_seconds` | INTEGER | NOT NULL, CHECK >= 0 | Accumulated duration |
| `rx_bytes` | INTEGER | NOT NULL, CHECK >= 0 | Cumulative downloaded bytes |
| `tx_bytes` | INTEGER | NOT NULL, CHECK >= 0 | Cumulative uploaded bytes |
| `last_sample_at_utc` | TEXT | NULL | Most recent 60-second sample |
| `down_mbps_60s` | REAL | NULL | Last evaluation-window download speed |
| `up_mbps_60s` | REAL | NULL | Last evaluation-window upload speed |
| `link_quality` | INTEGER | NULL, CHECK (`link_quality` BETWEEN 0 AND 100) | Wi-Fi signal strength when available |
| `connection_available` | INTEGER | NOT NULL, CHECK (`connection_available` IN (0,1)) | Last known connection state |

**Lifecycle**: written at session start, updated transactionally at most every 30 seconds, and
deleted after a clean completion once the final session row is committed. It is the source for
recovery and bounds recovery loss to at most 30 seconds. The 1-second live tick is an in-memory
value and is never written here; the 60-second `usage_samples` row is the persisted measurement
sample.

### `usage_samples`

One 60-second measurement sample used for statistics and baseline evidence.

| Column | Type | Constraints | Notes |
|--------|------|-------------|-------|
| `id` | INTEGER | PK AUTOINCREMENT | Internal identifier |
| `session_id` | INTEGER | NOT NULL, FK `sessions(id)` ON DELETE CASCADE | Owning session |
| `sampled_at_utc` | TEXT | NOT NULL | Sample timestamp |
| `interval_seconds` | INTEGER | NOT NULL, CHECK > 0 | Actual elapsed interval |
| `rx_bytes_cumulative` | INTEGER | NOT NULL, CHECK >= 0 | Counter value at sample |
| `tx_bytes_cumulative` | INTEGER | NOT NULL, CHECK >= 0 | Counter value at sample |
| `rx_delta_bytes` | INTEGER | NOT NULL, CHECK >= 0 | Bytes attributed to this sample |
| `tx_delta_bytes` | INTEGER | NOT NULL, CHECK >= 0 | Bytes attributed to this sample |
| `down_mbps` | REAL | NOT NULL, CHECK >= 0 | 60-second rolling download speed |
| `up_mbps` | REAL | NOT NULL, CHECK >= 0 | 60-second rolling upload speed |
| `link_quality` | INTEGER | NULL, CHECK (`link_quality` BETWEEN 0 AND 100) | Signal strength when available |

**Uniqueness**: `(session_id, sampled_at_utc)`.

**Attribution**: each sample's deltas are attributed to the local day/week/month containing
`sampled_at_utc`. A session that crosses midnight therefore has its usage attributed at sample
boundaries; this is the documented 60-second boundary granularity. A final sample is written at
stop so completed-session totals are exact.

**Indexes**: unique `(session_id, sampled_at_utc)`; non-unique `(sampled_at_utc)`.

### `speed_baselines`

The typical speed for one connection and direction.

| Column | Type | Constraints | Notes |
|--------|------|-------------|-------|
| `connection_id` | INTEGER | NOT NULL, FK `connections(id)` ON DELETE CASCADE | Owning connection |
| `direction` | TEXT | NOT NULL, CHECK (`direction` IN ('down','up')) | Direction |
| `mbps` | REAL | NOT NULL, CHECK > 0 | Baseline speed |
| `observation_seconds` | INTEGER | NOT NULL, CHECK >= 600 | Active observation time used |
| `sample_count` | INTEGER | NOT NULL, CHECK > 0 | Number of 60-second windows |
| `established_at_utc` | TEXT | NOT NULL | When the baseline was established |
| `updated_at_utc` | TEXT | NOT NULL | Last upward recalibration |

**Primary key**: `(connection_id, direction)`.

**Rules**: a baseline exists only after at least 10 minutes of active transfer. Automatic
updates are upward-only while no suspected drop is active. User recalibration replaces the row.
If one direction has never carried active traffic, its row is absent.

### `speed_drop_events`

A suspected sustained speed drop.

| Column | Type | Constraints | Notes |
|--------|------|-------------|-------|
| `id` | INTEGER | PK AUTOINCREMENT | Internal identifier |
| `session_id` | INTEGER | NOT NULL, FK `sessions(id)` ON DELETE CASCADE | Owning session |
| `connection_id` | INTEGER | NOT NULL, FK `connections(id)` ON DELETE RESTRICT | Measured connection |
| `direction` | TEXT | NOT NULL, CHECK (`direction` IN ('down','up')) | Direction that triggered |
| `started_at_utc` | TEXT | NOT NULL | Drop start |
| `ended_at_utc` | TEXT | NULL | When speed recovered; NULL while active |
| `observed_mbps` | REAL | NOT NULL, CHECK >= 0 | Observed 60-second average |
| `baseline_mbps` | REAL | NOT NULL, CHECK > 0 | Baseline at event start |
| `cycle_usage_bytes` | INTEGER | NOT NULL, CHECK >= 0 | Cumulative cycle usage at start |
| `link_quality` | INTEGER | NULL, CHECK (`link_quality` BETWEEN 0 AND 100) | Signal strength context when available |
| `status` | TEXT | NOT NULL DEFAULT 'suspected', CHECK (`status` = 'suspected') | Never stored as confirmed FUP |
| `notified_at_utc` | TEXT | NULL | Local notification time |
| `created_at_utc` | TEXT | NOT NULL | Row creation |

**Indexes**: `(connection_id, started_at_utc)`, `(session_id, started_at_utc)`.

**Rules**: one active event per connection/direction at a time; a new event requires recovery
and another sustained drop. Link quality is context only and never proves carrier throttling.

### `usage_cycles`

Singleton configuration for the cumulative usage cycle used by FUP correlation.

| Column | Type | Constraints | Notes |
|--------|------|-------------|-------|
| `id` | INTEGER | PK, CHECK (`id` = 1) | Singleton row |
| `start_day` | INTEGER | NOT NULL DEFAULT 1, CHECK (`start_day` BETWEEN 1 AND 31) | Configured cycle start day; clamped to month length |
| `anchor_date` | TEXT | NOT NULL | Local date used as the cycle anchor |
| `reset_at_utc` | TEXT | NULL | Optional user reset timestamp |
| `updated_at_utc` | TEXT | NOT NULL | Last change |

**Rules**: cumulative usage is summed from `reset_at_utc` if present, otherwise from the cycle
boundary computed from `start_day` and `anchor_date`. The start day may be 1–31. For a month
shorter than `start_day`, the cycle boundary for that month clamps to the last day of the month
(for example, day 31 becomes day 30 in April and day 28/29 in February). Resetting the counter
MUST NOT delete sessions or samples. The default is the first day of the month.

**Cycle boundary algorithm**: take today's local date. Starting with the current month, find the
most recent date whose day equals `min(start_day, days_in_that_month)`; if that date is after
today, repeat the rule for the previous month. The cycle starts at local 00:00 on that date and
never before `anchor_date`. Changing `start_day` sets `anchor_date` to the local date of the
change. A `reset_at_utc` later than the boundary overrides the boundary start for cumulative
usage.

### `alert_rules`

A user-configured usage threshold.

| Column | Type | Constraints | Notes |
|--------|------|-------------|-------|
| `id` | INTEGER | PK AUTOINCREMENT | Internal identifier |
| `threshold_bytes` | INTEGER | NOT NULL, CHECK > 0 | Threshold in bytes |
| `period` | TEXT | NOT NULL, CHECK (`period` IN ('session','day','week','month')) | Evaluation period |
| `enabled` | INTEGER | NOT NULL DEFAULT 1, CHECK (`enabled` IN (0,1)) | Rule state |
| `metric` | TEXT | NOT NULL DEFAULT `'total'`, CHECK (`metric` IN ('total','download','upload')) | Threshold applies to downloaded + uploaded, downloaded, or uploaded bytes |
| `last_notified_period_key` | TEXT | NULL | Prevents duplicate notification |
| `created_at_utc` | TEXT | NOT NULL | Row creation |
| `updated_at_utc` | TEXT | NOT NULL | Row update |

### `alert_events`

An immutable record that a rule fired.

| Column | Type | Constraints | Notes |
|--------|------|-------------|-------|
| `id` | INTEGER | PK AUTOINCREMENT | Internal identifier |
| `rule_id` | INTEGER | NOT NULL, FK `alert_rules(id)` ON DELETE CASCADE | Owning rule |
| `fired_at_utc` | TEXT | NOT NULL | Fire time |
| `period_key` | TEXT | NOT NULL | `session:<id>`, `day:YYYY-MM-DD`, `week:YYYY-Www`, `month:YYYY-MM` |
| `usage_bytes` | INTEGER | NOT NULL, CHECK >= 0 | Usage at fire time |

**Uniqueness**: `(rule_id, period_key)` guarantees at most one event per rule per period.

### `app_settings`

Small key/value store for UI and behavior preferences.

| Column | Type | Constraints | Notes |
|--------|------|-------------|-------|
| `key` | TEXT | PK | Setting name |
| `value` | TEXT | NOT NULL | Serialized scalar |
| `updated_at_utc` | TEXT | NOT NULL | Last change |

**Known keys**:
| Key | Value | Validation |
|-----|-------|------------|
| `designated_connection_id` | integer as text | Must reference an existing connection |
| `drop_threshold_percent` | integer 10–90 | Default `50` |
| `drop_duration_seconds` | integer 60–600 | Default `120` |
| `window_width` | integer | Minimum 1024 |
| `window_height` | integer | Minimum 600 |
| `show_all_interfaces` | `0`/`1` | Default `0` |

## Relationships and deletion behavior

| Parent | Child | On delete |
|--------|-------|-----------|
| `connections` | `sessions` | RESTRICT (preserve history) |
| `connections` | `speed_baselines` | CASCADE |
| `connections` | `speed_drop_events` | RESTRICT |
| `sessions` | `usage_samples` | CASCADE |
| `sessions` | `session_gaps` | CASCADE |
| `sessions` | `session_checkpoints` | CASCADE |
| `sessions` | `speed_drop_events` | CASCADE |
| `alert_rules` | `alert_events` | CASCADE |

## State transitions

```text
Session
  (none) ──start──> active ──stop──> completed
                      │
                      └──startup detection──> interrupted
                                                 │
                                                 ├──resume──> active
                                                 └──finalize──> recovered

Drop event
  (none) ──criteria met──> suspected (active) ──speed recovers──> ended
                                                          │
                                                          └──new sustained drop──> new suspected

Alert rule
  armed ──threshold crossed──> fired (period_key recorded) ──new period──> armed
```

## Derivation rules

- **Session total** = final cumulative counter values minus start values, excluding samples lost
  to a counter reset. Final totals are authoritative; sample deltas are for period attribution.
- **Cumulative cycle usage** = sum of `rx_delta_bytes` + `tx_delta_bytes` from samples at or
  after the cycle start (or reset), plus the current unpersisted session delta.
- **Day/month totals** = SQL aggregation of sample deltas grouped by local date/month.
- **Week totals** = aggregation of daily totals using ISO week numbers (`date.isocalendar()`),
  with Monday as the first day.
- **Observed FUP range** = min–max of `cycle_usage_bytes` across at least three suspected drop
  events, plus median and sample count. No estimate is produced below three events.
- **Session duration** = accumulated active session time excluding `recovery` gaps; connection
  and suspend gaps are displayed but not subtracted.
- **Recovery loss** = usage between the last checkpoint and the interruption; bounded by the
  30-second checkpoint interval. The 1-second live tick is not persisted; the 60-second sample
  is the persisted measurement sample, so the checkpoint loss is within the current uncommitted
  sample.
- **Period-attributed CSV row** = for a session intersecting the selected period, the sum of
  sample deltas whose `sampled_at_utc` falls inside that period, plus the session duration
  intersected with that period and excluding recovery gaps. Connection and suspend gaps remain in
  duration, matching the session rules. Suspicious drop events are counted when their
  `started_at_utc` falls inside the period. Summing filtered rows equals the period total.
  Full-history rows use whole-session totals, and the export `scope` column records `period` or
  `session`.

## Validation and integrity checks

- Only one open session can exist; enforced by a partial unique index.
- `sessions.rx_bytes`/`tx_bytes` are monotonic within a session; resets are recorded as gaps and
  never reduce totals.
- `usage_samples.rx_delta_bytes`/`tx_delta_bytes` are non-negative and sum to no more than the
  session total; any residual is explained by recorded gaps.
- `session_gaps.duration_seconds` matches the timestamp difference within one second; a
  `counter_reset` gap has zero duration and records the reset event.
- `app_settings` known keys validate against their table: `designated_connection_id` references an
  existing connection, drop thresholds and window minima stay in range, and `show_all_interfaces`
  is `0` or `1`.
- Filtered CSV rows derived from period-attributed samples sum to the period totals shown in the
  app; full-history rows use whole-session totals.
- `speed_drop_events.baseline_mbps` is positive and must match an existing baseline at event
  creation.
- `alert_events` is unique per `(rule_id, period_key)`.
- `usage_samples.sampled_at_utc` is unique per session.
- All timestamps round-trip through UTC ISO 8601; local conversion happens only at display and
  aggregation boundaries.
- Deleting a session removes all derived rows and immediately changes statistics and correlation
  results.
- The database directory is created with mode `0700` and the database file with mode `0600`; no
  session data is written outside the data directory.

## Migration strategy

- Initial schema version: `PRAGMA user_version = 1`; version 2 adds
  `alert_rules.metric` with a `'total'` default so existing rules keep their behavior.
- Migrations are forward-only, ordered, and applied inside a transaction at startup.
- Before applying a migration to a non-empty database, copy the file with SQLite's backup API to
  a timestamped local backup; remove the backup only after the migration commits.
- If a migration fails, roll back and show an actionable error; do not start monitoring against a
  partially migrated database.
- Unknown future versions are refused with a clear message rather than opened read-write.
