# Implementation Plan: Mobile Data Monitor

**Branch**: `main` | **Date**: 2026-12-14 | **Spec**: [spec.md](./spec.md)

**Feature Directory**: `specs/001-mobile-data-usage-monitor/` (the directory retains the
spec-kit feature identifier while work is performed on `main`)

**Input**: Feature specification from `specs/001-mobile-data-usage-monitor/spec.md`

## Summary

Build a single-process, unprivileged Python 3 desktop application for Ubuntu that measures the
host's traffic over a user-designated phone hotspot. GTK 4 via PyGObject provides the native
dark interface. NetworkManager's D-Bus API supplies connection identity, reconnection events,
and Wi-Fi signal context; Linux per-interface sysfs counters supply byte counts. One 1 Hz GLib
timer computes live and rolling speeds, persists 60-second samples plus a 30-second recovery
checkpoint to SQLite, and drives usage alerts, suspected FUP drop detection, and correlation.

The architecture is deliberately small: no web runtime, no background daemon, no packet capture,
no root, no telemetry, no ORM, and no Matplotlib in v1. Domain logic is pure Python; adapters
isolate D-Bus, sysfs, SQLite, notifications, and GTK so critical behavior is testable offline.

## Technical Context

**Language/Version**: Python 3.10+ (Ubuntu 22.04 LTS) and 3.12 (Ubuntu 24.04 LTS)

**Primary Dependencies**: GTK 4.6+ and PyGObject 3.42+ with GLib/Gio (system packages);
NetworkManager 1.36+ D-Bus API (system service); SQLite 3.37+ through the Python standard library
`sqlite3`. No third-party runtime Python packages.

**Storage**: Local SQLite 3 database in `$XDG_DATA_HOME/mobile-data-monitor/`, WAL mode,
versioned migrations, 60-second usage samples, 30-second recovery checkpoint.

**Testing**: `pytest` (development-only dependency), `unittest.mock`, temporary SQLite databases,
fake NetworkManager and sysfs adapters, injectable clocks; `xvfb-run` GTK tests required for
accessibility, responsive layout, interaction budgets, and history pagination.

**Target Platform**: Ubuntu 22.04 and 24.04 LTS desktop, x86-64, GNOME/Ubuntu session. Runs as a
normal unprivileged user.

**Project Type**: Native desktop application — single project.

**Performance Goals**: Live values refresh at least once per second; connection loss is visible
within 2 seconds; alerts fire within 10 seconds; suspected drops are detected within 2 minutes;
day/week/month statistics for 12 months and up to 10,000 sessions load in under 2 seconds; a
12-month CSV export completes in under 5 seconds; at most 200 MB RSS and 2% average CPU while
monitoring; at most 1% average CPU while idle.

**Constraints**: No Electron, Docker, Node.js, or web server. No root for normal monitoring. No
external services, telemetry, update checks, or off-device data flow. All features work offline
except for the monitored connection. SQLite is the only persistent store. Matplotlib is excluded
unless a future specification explicitly requires rich charts; optional simple charts would use
GTK's Cairo drawing context.

**Packaging**: Ship a `.deb` with the application, desktop entry, icon, and Debian metadata.
Package removal (`apt remove`) MUST delete installed program files, desktop entry, and icon but
MUST preserve the user's XDG data directory. Purging (`apt purge`) MUST NOT delete user data
silently; if purge cleanup is implemented, it MUST be limited to package-owned paths and MUST
document that session history remains under `$XDG_DATA_HOME/mobile-data-monitor/` unless the user
deletes it explicitly. The app MUST also provide a manual "Delete all local data" action that
requires explicit confirmation; removing the documented XDG data directory is the only other
supported bulk-removal path.

**Scale/Scope**: One user and one machine. History retained indefinitely; approximately 525,000
60-second samples per year of continuous monitoring. Three primary views (Dashboard, History,
FUP Correlation) plus Alerts/Settings, a session detail panel, and native dialogs.

## Architecture Overview

```text
┌─────────────────────────────────────────────────────────────┐
│ GTK 4 UI (main loop)                                        │
│ Dashboard · History · Correlation · Alerts/Settings          │
│ Native widgets + project CSS, forced dark theme              │
└───────────────┬─────────────────────────────────────────────┘
                │ callbacks / read models
┌───────────────▼─────────────────────────────────────────────┐
│ Application services                                        │
│ SessionService · RecoveryService · AlertService             │
│ ExportService · NotificationService                         │
└───────┬───────────────────┬───────────────────┬─────────────┘
        │                   │                   │
┌───────▼─────────┐ ┌───────▼─────────┐ ┌───────▼─────────────┐
│ NetworkManager  │ │ TrafficSource   │ │ Repository          │
│ D-Bus adapter   │ │ sysfs adapter   │ │ SQLite + migrations │
└───────┬─────────┘ └───────┬─────────┘ └───────┬─────────────┘
        │ local D-Bus       │ kernel counters    │ local file
        ▼                   ▼                    ▼
  org.freedesktop.   /sys/class/net/...   ~/.local/share/
  NetworkManager                           mobile-data-monitor/
```

**Runtime model**: One GTK main loop, one SQLite connection on the main thread for normal
operation, and one timer that runs only while a session is active. No threads in the measurement
or persistence core path. The 1-second tick is an
in-memory display/sampling tick and is never persisted. A 60-second `usage_samples` row is
written transactionally for statistics and baseline evidence; a 30-second `session_checkpoints`
row is written transactionally for recovery. On crash, at most the current 30-second checkpoint
interval is lost, which is within the current uncommitted 60-second sample; "sample" in the
constitution's recovery guarantee means the 60-second persisted usage sample, while the checkpoint
is the recovery record. History uses paginated, virtualized GTK list models so a 10,000-session
history is never materialized in full. Statistics, history paging, and CSV export are synchronous
unless benchmarks exceed 200 ms, at which point the slow path moves to a short-lived worker that
opens its own read-only SQLite connection; if the benchmark fails, that worker is implemented
before release.

**Connection identity**: `identity_key` uses normalized UUID+SSID, then SSID+BSSID, then a
provisional type+name key that requires explicit confirmation. UUIDs are lowercased, SSIDs are
kept exact, BSSIDs are uppercased colon-separated hex, and null components are omitted; ambiguous
matches are never merged automatically. Interface name is metadata only.

**Resource measurement**: RAM and CPU budgets are verified against the real GTK process launched
under `xvfb`, not only against a fake sampler. History and statistics queries are indexed and
bounded; pagination and virtualized list models prevent unbounded in-memory history.

**State ownership**: `SessionService` owns the active session, totals, duration, and rolling
windows. `RecoveryService` owns startup detection and resume/finalize. `AlertService` owns
period counters and rule evaluation. The UI observes read-only snapshots; domain objects do not
import GTK, D-Bus, or SQLite.

## Constitution Check

*GATE: Must pass before Phase 0 research. Re-checked after Phase 1 design.*

| Principle | Gate | Status | Evidence |
|-----------|------|--------|----------|
| I. Native Ubuntu Desktop Application | Native GTK 4 app; no browser, server, daemon, or root | PASS | Single GTK application process; systemd/NetworkManager are only consumed services; `.deb` packaging planned |
| II. Resource Efficiency First | Explicit RAM/CPU budgets; no busy loops; no unnecessary work while idle | PASS | 1 Hz timer only while monitoring; no idle timer; 60-second samples; no per-second DB writes; no Matplotlib |
| III. Modular, Maintainable, Documented Code | Layered modules, docs, no duplicated logic | PASS | Pure `domain/`, adapter `services/`, GTK `ui/`; docstrings and design docs |
| IV. Privacy by Design: Data Stays Local | Local-only data; no payload inspection | PASS | SQLite under XDG data dir with `0700`/`0600`; only byte counters read; no off-device flow |
| V. No External Services or Telemetry | No analytics, update checks, or remote APIs | PASS | No HTTP client or telemetry dependency; NetworkManager and sysfs are local; notifications are local |
| VI. Reliable Traffic Measurements | Documented source, units, resets, gaps, restart handling, tests | PASS | Per-interface kernel counters; reset/discontinuity rules; 3 s/60 s windows; recovery checkpoint; tests |
| VII. Durable SQLite Persistence | SQLite only; versioned transactional migrations; crash recovery | PASS | stdlib `sqlite3`, WAL, `PRAGMA user_version`, 30-second checkpoint, forward-only migrations |
| VIII. Automated Tests for Critical Components | Offline deterministic tests for measurement, persistence, recovery, budgets | PASS | pytest suite with fake D-Bus/sysfs, temporary DB, clock injection, performance benchmarks |
| IX. Minimal Dependencies | Every dependency justified; no unnecessary runtime packages | PASS | GTK 4/PyGObject/NetworkManager/SQLite only; stdlib for the rest; pytest dev-only; Matplotlib and libadwaita rejected |
| Technology & Platform Constraints | Ubuntu LTS, native binary/package, SQLite only, offline, local data | PASS | GTK 4 system stack; SQLite; no web runtime; `.deb` planned; data confined to XDG directory |

**Pre-design result**: PASS — no violations, no complexity exceptions.

### Post-design re-check (Phase 1)

The design artifacts introduce no new runtime dependency, network path, background service, or
unmeasured resource cost. The data model uses only SQLite; the contracts cover the local D-Bus
and sysfs interfaces; the quickstart validates offline operation and resource budgets.

**Post-design result**: PASS — no violations, no complexity exceptions.

## Project Structure

### Documentation (this feature)

```text
specs/001-mobile-data-usage-monitor/
├── plan.md              # This file
├── research.md          # Phase 0 decisions and alternatives
├── data-model.md        # Phase 1 SQLite schema and rules
├── quickstart.md        # Phase 1 validation guide
├── contracts/
│   ├── network-manager.md
│   ├── traffic-counters.md
│   ├── csv-export.md
│   └── notifications.md
├── checklists/
│   └── reliability.md
└── spec.md
```

`tasks.md` will be produced by `/speckit.tasks`; it is not part of this phase.

### Source Code (repository root)

```text
pyproject.toml
README.md

src/mobile_data_monitor/
├── __init__.py
├── __main__.py
├── app.py                     # Gtk.Application lifecycle
├── constants.py               # App ID, paths, defaults, schema version
├── domain/
│   ├── __init__.py
│   ├── models.py              # Dataclasses: Connection, Session, Sample, DropEvent, AlertRule
│   ├── units.py               # Byte/GB/Mbps/duration formatting
│   ├── periods.py             # Day/week/month filter model and range helpers
│   ├── measurement.py         # Rolling windows, deltas, counter continuity
│   ├── baseline.py            # Warm-up baseline and suspected-drop detector
│   ├── correlation.py         # Observed FUP range/median
│   └── alert_rules.py         # Period keys and threshold evaluation
├── services/
│   ├── __init__.py
│   ├── clock.py               # Injectable boottime/wall-clock interface
│   ├── network_manager.py     # Gio.DBusProxy NetworkManager adapter
│   ├── traffic_source.py      # sysfs counter reader
│   ├── repository.py          # SQLite queries and transactions
│   ├── migrations.py          # Forward-only schema migrations
│   ├── settings_service.py    # Known-key and cross-field settings validation
│   ├── session_service.py     # Active session, totals, duration, sampling
│   ├── recovery_service.py    # Interrupted-session detection and resume/finalize
│   ├── alert_service.py       # Rule evaluation and once-per-period state
│   ├── notification_service.py# Gio.Notification wrapper + in-app fallback
│   ├── query_worker.py        # Conditional read-only fallback for slow queries
│   └── export_service.py      # CSV streaming and atomic write
├── ui/
│   ├── __init__.py
│   ├── main_window.py         # Header bar, navigation, window state
│   ├── dashboard_view.py      # Connection, live metrics, start/stop, baseline status
│   ├── history_view.py        # Paginated session list, filters, detail panel, export
│   ├── correlation_view.py    # Suspected drops and observed range
│   ├── alerts_view.py         # Alert rule editor and event list
│   ├── recovery_dialog.py     # Resume/finalize prompt for interrupted sessions
│   ├── settings_dialog.py     # Cycle start, thresholds, connection options
│   ├── widgets.py            # Small reusable GTK widgets
│   └── style.css              # Dark, minimal theme overrides

tests/
├── unit/                      # Pure domain logic
├── integration/               # SQLite, recovery, statistics, CSV, fakes
├── ui/                        # Required xvfb GTK tests
└── fixtures/                  # Scripted counters, D-Bus snapshots, sample databases

data/
├── io.github.mobiledatamonitor.MobileDataMonitor.desktop
└── icons/hicolor/scalable/apps/io.github.mobiledatamonitor.MobileDataMonitor.svg

packaging/
└── debian/                    # Added during packaging task
```

### Structure Decision

Single-project desktop layout with three layers:

- **`domain/`** contains pure Python logic and data classes. It has no GTK, Gio, SQLite, or
  filesystem imports, so measurement, baseline, correlation, and formatting are tested headlessly.
- **`services/`** contains adapters and orchestration. NetworkManager, sysfs, SQLite, clocks,
  notifications, and CSV live here behind small interfaces that tests can replace.
- **`ui/`** contains GTK widgets and view models. UI code reads snapshots and calls service
  methods; it does not calculate usage or touch SQLite directly.

No separate backend/frontend, package-per-feature, or web layer is warranted for a single-user
desktop app. The layout keeps the critical measurement and persistence paths isolated and
testable while keeping the runtime small.

## Implementation Outline

1. **Foundation**: package skeleton, `pyproject.toml`, constants, units, SQLite repository and
   migrations, settings, and schema tests.
2. **Adapters**: NetworkManager D-Bus discovery/identity/signals, sysfs counter reader, injectable
   clock, and fake implementations.
3. **Session core**: 1 Hz sampler, 3 s/60 s windows, session totals/duration, 30-second checkpoint,
   stop/finalize, and recovery.
4. **UI shell**: GTK application window, dark CSS, dashboard, connection selection, live metrics,
   start/stop, and error states.
5. **History and export**: paginated session list with virtualized GTK models, details,
   day/week/month filters, and CSV export. Filtered exports use period-attributed per-session
   values and a `scope=period` column so rows sum to the selected period totals; full-history
   exports use whole-session values and `scope=session`. All session states are exported, and open
   sessions leave the end timestamp empty.
6. **Intelligence**: usage alerts and notifications, baseline warm-up, suspected drop detection,
   cycle configuration, and FUP correlation.
7. **Hardening**: complete automated tests, 10,000-session/12-month benchmarks, resource checks,
   packaging, and documentation.

## Complexity Tracking

> **Fill ONLY if Constitution Check has violations that must be justified**

None. The design introduces no constitutional violations and requests no complexity exceptions.
Matplotlib, libadwaita, an ORM, a background daemon, and a web runtime were each deliberately
rejected in `research.md` to preserve the low-resource, minimal-dependency design.
