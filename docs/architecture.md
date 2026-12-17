# Architecture

## Overview

Mobile Data Monitor is one unprivileged GTK 4 process. There is no daemon, web server, browser
runtime, container, ORM, or packet capture. A single 1 Hz GLib timer computes live values;
60-second usage samples and 30-second recovery checkpoints are the only periodic writes.
Adapters isolate every OS boundary (D-Bus, sysfs, SQLite, notifications, GTK) so the domain is
pure Python and the critical behavior is testable offline.

```text
GTK widgets (ui)  ──►  orchestration (services)  ──►  pure rules (domain)
                             │
                             ├──► SQLite (repository, migrations)
                             ├──► NetworkManager D-Bus (network_manager)
                             ├──► sysfs counters (traffic_source)
                             └──► local notifications (notification_service)
```

## Layers

### Domain

`src/mobile_data_monitor/domain/` is dependency-free Python (standard library only):

- `models.py` — dataclasses mirroring the canonical schema, validating enums and ranges at
  construction so invalid states cannot reach SQLite.
- `units.py` — decimal GB/Mbps conversion, duration and timestamp formatting, local
  time-zone resolution, and day/week/month boundary helpers using `zoneinfo`.
- `periods.py` — the local `Period` model with `day:`, `week:` (ISO, Monday start), and
  `month:` keys, labels, navigation, and UTC boundaries.
- `measurement.py` — rolling averages, byte-delta math, counter reset/suspend handling, and
  recovery resume that restores checkpoint totals and re-baselines counters.
- `baseline.py` — median warm-up baseline (10 active minutes), upward-only adaptation,
  freeze during a suspected drop, and the sustained-drop detector with recovery hysteresis.
- `correlation.py` — monthly cycle-boundary search with clamping and anchor dates, plus the
  observed min-max/median estimate that exists only with at least three events.
- `alert_rules.py` — alert period keys, threshold evaluation, and human-readable labels.

### Services

`src/mobile_data_monitor/services/` owns state and OS boundaries:

- `repository.py` + `migrations.py` — the only modules that know the SQL schema. Versioned
  migrations back up a non-empty database before upgrading, and every query is explicit.
- `session_service.py` — start/tick/stop, samples, checkpoints, connection-outage handling,
  baseline/drop evaluation at sample boundaries, recovery reattach, and change listeners.
- `recovery_service.py` — interrupted-session detection (marking stale `active` rows),
  Resume with a visible excluded gap, and Finalize at the checkpoint.
- `alert_service.py` + `alert_rules.py` + `notification_service.py` — once-per-period alert
  evaluation seeded from SQLite, atomic event + `last_notified_period_key` writes, and local
  Gio notifications with stable IDs and an in-app fallback.
- `export_service.py` — streaming CSV export with UTF-8 BOM, same-directory temporary file,
  flush/fsync, and atomic `os.replace`; it only reads the database.
- `network_manager.py`, `traffic_source.py`, `clock.py`, `logging_utils.py` — local adapters.

### User interface

`src/mobile_data_monitor/ui/` contains GTK 4 widgets only: `main_window.py` (navigation and
start/stop), `dashboard_view.py` (live metrics, connection selector, baseline/drop context),
`history_view.py` (statistics panel, paged sessions, details, CSV export), `correlation_view.py`,
`alerts_view.py`, `recovery_dialog.py`, `settings_dialog.py`, `widgets.py`, and `style.css`.
No widget performs SQL or reads counters directly.

## Measurement cadence

| Cadence | Purpose | Persistence |
|---------|---------|-------------|
| 1 s | live totals/speeds and duration | in memory only |
| 60 s | `usage_samples` for statistics and baseline evidence | SQLite |
| 30 s | `session_checkpoints` for crash recovery | SQLite |
| 5 s max | alert rule evaluation | SQLite on fire only |
| on change | NetworkManager signals plus window-focus reconciliation | SQLite metadata only |

The display window is about 3 seconds; baseline and drop evaluation use the 60-second rolling
average of active-transfer seconds. Idle seconds add no speed samples.

## Persistence and migrations

The database is `$XDG_DATA_HOME/mobile-data-monitor/mobile-data-monitor.sqlite3` (directory
`0700`, file `0600`) with WAL journaling, foreign keys, a 5-second busy timeout, and normal
synchronous mode. Schema version 1 is the current version; migrations run in one transaction
per version and never downgrade a newer database. Usage is attributed to the local period
containing each sample's `sampled_at_utc`, with UTC ISO strings used for comparisons.

Serialization rules: the 1-second tick is never stored; a final sample at stop makes completed
totals exact; recovery checkpoints bound crash loss to 30 seconds; recovery gaps are excluded
from duration, while connection and suspend gaps remain visible but part of wall-clock
duration.

## Error handling and recovery

- Counter resets rebase without negative totals and record a `counter_reset` gap.
- Suspend intervals record a `suspend` gap with no fabricated bytes.
- Hotspot loss pauses counting, records a `connection` gap, notifies once per outage, and
  never switches to another connection; a different connection requires confirmation.
- Disk write failures keep the session open, set `disk_write_failed`, and notify the user.
- An unclean exit leaves the session open; the next launch marks it interrupted and offers
  Resume or Finalize. Resume re-baselines counters and excludes the gap; Finalize ends at the
  checkpoint and marks the session recovered.
- A corrupt or unreadable database is reported without overwriting recoverable data.

## Privacy and resource budgets

All data is local. The app opens no outbound sockets, performs no update checks or telemetry,
and uses only local D-Bus, sysfs, SQLite, and the desktop notification service. Resource
targets are ≤200 MB RSS and ≤2% average CPU while monitoring, and ≤1% average CPU while idle.
The 1 Hz timer is the only periodic work; there is no busy loop, and history queries are
bounded pages.

## Query worker decision (T155)

Statistics, history, and export benchmarks are executed in `tests/integration/`. The measured
threshold decision is recorded in [validation-results.md](validation-results.md): the async
read-only worker in `services/query_worker.py` is only required if any benchmark exceeds
200 ms. The benchmarks stay far below that threshold on the reference machine, so the
synchronous bounded-page design is retained; no worker is shipped.

## Constitution principle mapping

- **I. Native Ubuntu desktop**: GTK 4 widgets, a `.desktop` entry, and no browser/server.
- **II. Resource efficiency**: bounded pages, one timer, `/proc`-based budget test.
- **III. Modular documented code**: layered packages with docstrings enforced by
  `tests/unit/test_docstrings.py`.
- **IV. Privacy and local data**: XDG-only storage, permission tests, privacy audit.
- **V. No external services or telemetry**: offline/privacy tests and source audit.
- **VI. Reliable measurements**: counter-continuity, isolation, boundary, accuracy, and
  reproducibility tests.
- **VII. SQLite persistence**: versioned migrations, checkpoints, and atomic alert writes.
- **VIII. Automated tests**: offline unit/integration/UI suites plus the traceability matrix.
- **IX. Minimal dependencies**: standard library plus documented system packages only.
