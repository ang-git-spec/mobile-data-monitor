# Tasks: Mobile Data Monitor

**Input**: Design documents from `specs/001-mobile-data-usage-monitor/`

**Prerequisites**: `plan.md`, `spec.md`, `research.md`, `data-model.md`, `contracts/`, `quickstart.md`, `checklists/reliability.md`

**Tests**: REQUIRED. The user explicitly requested automated offline tests for measurement, counter resets/gaps, SQLite migrations/recovery, connection isolation, and FUP/speed-drop detection. Write the listed tests first, confirm they fail, then implement. All automated tests MUST run offline, without root, without a real network, and without a physical phone; use the fakes and fixtures from Phase 2.

**Organization**: Tasks are grouped by user story so each story is independently implementable and testable. `data-model.md` is the canonical source for field constraints; implementing tasks cite constrained fields as `data-model.md` `Entity.field`.

## Format: `[ID] [P?] [Story] Description`

- **[P]**: Can run in parallel (different files, no dependency on an incomplete task)
- **[Story]**: User story label (`US1`–`US9`) for user-story phase tasks only
- Every task includes an exact file path

## Path Conventions

Single-project desktop layout from `plan.md`: `src/mobile_data_monitor/`, `tests/`, `data/`, `packaging/`, and repository-root `pyproject.toml` / `README.md` / `docs/`.

---

## Phase 1: Setup (Shared Infrastructure)

**Purpose**: Initialize the repository structure, packaging metadata, and test/documentation scaffolding.

- [X] T001 Create the repository directory structure and package placeholders per `plan.md`: `src/mobile_data_monitor/{domain,services,ui}/`, `tests/{unit,integration,ui,fixtures}/`, `data/icons/hicolor/scalable/apps/`, `packaging/debian/`, and `docs/`.
- [X] T002 [P] Create `pyproject.toml` with setuptools, Python `>=3.10`, `gui-scripts` entry point `mobile-data-monitor = mobile_data_monitor.__main__:main`, and `[project.optional-dependencies] dev = ["pytest>=8"]`; declare no third-party runtime dependencies.
- [X] T003 [P] Create `src/mobile_data_monitor/__init__.py`, `src/mobile_data_monitor/__main__.py` (entry function stub), and `src/mobile_data_monitor/constants.py` with app ID `io.github.mobiledatamonitor.MobileDataMonitor`, XDG data path, schema version `1`, and default thresholds.
- [X] T004 [P] Configure pytest in `pyproject.toml` and `tests/conftest.py`: `pythonpath = ["src"]`, headless markers, `xvfb` marker, temporary-database fixture, and a marker for tests that require a display.
- [X] T005 [P] Add ignore rules for `.venv/`, `__pycache__/`, `.pytest_cache/`, `build/`, `dist/`, `*.sqlite3`, `*-wal`, and `*-shm` to `.gitignore` without removing existing entries.
- [X] T006 [P] Create `README.md` with project summary, constitution link, system prerequisites, run-from-source command, and offline test command; leave feature details for T121.
- [X] T007 [P] Create `tests/fixtures/README.md` describing the recorded D-Bus snapshots and scripted counter sequences that later tasks will add.
- [X] T008 [P] Create `docs/architecture.md` and `docs/testing.md` section skeletons with headings only, to be completed in T122 and T123.

**Checkpoint**: Repository scaffolding, test configuration, and documentation placeholders exist.

---

## Phase 2: Foundational (Blocking Prerequisites)

**Purpose**: Shared models, units, clock, SQLite schema and migrations, repositories, fakes, and logging that every user story depends on.

**⚠️ CRITICAL**: No user-story phase may begin until this phase is complete.

- [X] T009 [P] Implement domain dataclasses and validation helpers in `src/mobile_data_monitor/domain/models.py` for `Connection`, `Session`, `SessionGap`, `SessionCheckpoint`, `UsageSample`, `SpeedBaseline`, `SpeedDropEvent`, `UsageCycle`, `AlertRule`, `AlertEvent`, and `AppSetting`.
- [X] T010 [P] Implement formatting and conversion helpers in `src/mobile_data_monitor/domain/units.py`: bytes to decimal GB, bits per second to decimal Mbps, `HH:MM:SS` duration, and local-time timestamp display.
- [X] T011 [P] Implement the injectable clock in `src/mobile_data_monitor/services/clock.py` using `CLOCK_BOOTTIME` with `time.monotonic()` fallback and a separate wall-clock source.
- [X] T012 Implement the SQLite connection factory and PRAGMAs in `src/mobile_data_monitor/services/repository.py`: WAL, `foreign_keys=ON`, `busy_timeout=5000`, `synchronous=NORMAL`, XDG data directory mode `0700`, and database file mode `0600`.
- [X] T013 Implement the forward-only migration runner in `src/mobile_data_monitor/services/migrations.py` using `PRAGMA user_version`, transactional application, backup-before-migrate, and refusal of unknown future versions.
- [X] T014 Create migration 1 tables `connections` and `app_settings` in `src/mobile_data_monitor/services/migrations.py`, enforcing `data-model.md` `connections.id`, `connections.identity_key`, `connections.nm_uuid`, `connections.ssid`, `connections.bssid`, `connections.interface_name`, `connections.device_type`, `connections.display_name`, `connections.first_seen_at_utc`, `connections.last_seen_at_utc`, `connections.created_at_utc`, `connections.updated_at_utc`, `app_settings.key`, `app_settings.value`, and `app_settings.updated_at_utc`.
- [X] T015 Create migration 1 tables `sessions` and `session_gaps` in `src/mobile_data_monitor/services/migrations.py`, enforcing `data-model.md` `sessions.id`, `sessions.connection_id`, `sessions.started_at_utc`, `sessions.ended_at_utc`, `sessions.duration_seconds`, `sessions.rx_bytes`, `sessions.tx_bytes`, `sessions.state`, `sessions.recovery_gap_seconds`, `sessions.created_at_utc`, `sessions.updated_at_utc`, the partial unique open-session index on `sessions.state`, `session_gaps.id`, `session_gaps.session_id`, `session_gaps.kind`, `session_gaps.started_at_utc`, `session_gaps.ended_at_utc`, `session_gaps.duration_seconds`, and `session_gaps.note`.
- [X] T016 Create migration 1 tables `session_checkpoints` and `usage_samples` in `src/mobile_data_monitor/services/migrations.py`, enforcing `data-model.md` `session_checkpoints.session_id`, `session_checkpoints.checked_at_utc`, `session_checkpoints.duration_seconds`, `session_checkpoints.rx_bytes`, `session_checkpoints.tx_bytes`, `session_checkpoints.last_sample_at_utc`, `session_checkpoints.down_mbps_60s`, `session_checkpoints.up_mbps_60s`, `session_checkpoints.link_quality`, `session_checkpoints.connection_available`, `usage_samples.id`, `usage_samples.session_id`, `usage_samples.sampled_at_utc`, `usage_samples.interval_seconds`, `usage_samples.rx_bytes_cumulative`, `usage_samples.tx_bytes_cumulative`, `usage_samples.rx_delta_bytes`, `usage_samples.tx_delta_bytes`, `usage_samples.down_mbps`, `usage_samples.up_mbps`, `usage_samples.link_quality`, and the unique `(session_id, sampled_at_utc)` constraint.
- [X] T017 Create migration 1 tables `speed_baselines`, `speed_drop_events`, and `usage_cycles` in `src/mobile_data_monitor/services/migrations.py`, enforcing `data-model.md` `speed_baselines.connection_id`, `speed_baselines.direction`, `speed_baselines.mbps`, `speed_baselines.observation_seconds`, `speed_baselines.sample_count`, `speed_baselines.established_at_utc`, `speed_baselines.updated_at_utc`, `speed_drop_events.id`, `speed_drop_events.session_id`, `speed_drop_events.connection_id`, `speed_drop_events.direction`, `speed_drop_events.started_at_utc`, `speed_drop_events.ended_at_utc`, `speed_drop_events.observed_mbps`, `speed_drop_events.baseline_mbps`, `speed_drop_events.cycle_usage_bytes`, `speed_drop_events.link_quality`, `speed_drop_events.status`, `speed_drop_events.notified_at_utc`, `speed_drop_events.created_at_utc`, `usage_cycles.id`, `usage_cycles.start_day` with CHECK (`start_day` BETWEEN 1 AND 31), `usage_cycles.anchor_date`, `usage_cycles.reset_at_utc`, and `usage_cycles.updated_at_utc`.
- [X] T018 Create migration 1 tables `alert_rules` and `alert_events` in `src/mobile_data_monitor/services/migrations.py`, enforcing `data-model.md` `alert_rules.id`, `alert_rules.threshold_bytes`, `alert_rules.period`, `alert_rules.enabled`, `alert_rules.last_notified_period_key`, `alert_rules.created_at_utc`, `alert_rules.updated_at_utc`, `alert_events.id`, `alert_events.rule_id`, `alert_events.fired_at_utc`, `alert_events.period_key`, `alert_events.usage_bytes`, and the unique `(rule_id, period_key)` constraint.
- [X] T019 [P] Implement repository mappers and CRUD for connections, app settings, and sessions in `src/mobile_data_monitor/services/repository.py`.
- [X] T020 [P] Implement repository mappers and CRUD for usage samples, session checkpoints, and session gaps in `src/mobile_data_monitor/services/repository.py`.
- [X] T021 [P] Implement repository mappers and CRUD for speed baselines, speed drop events, and usage cycles in `src/mobile_data_monitor/services/repository.py`.
- [X] T022 [P] Implement repository mappers and CRUD for alert rules and alert events in `src/mobile_data_monitor/services/repository.py`.
- [X] T023 Implement shared offline test fakes in `tests/fixtures/fakes.py`: `FakeNetworkManager`, `FakeTrafficSource` (scripted counters, resets, missing files, permission errors, long gaps), `FakeClock`, and `FakeNotifier`.
- [X] T024 Implement logging and error scaffolding in `src/mobile_data_monitor/services/logging_utils.py`: stderr-only, rate-limited diagnostics, no payload or identifier leakage, and no remote destination.
- [X] T025 [P] Write unit tests for units and formatting in `tests/unit/test_units.py`: decimal GB, Mbps, duration, and local timestamp conversion.
- [X] T026 [P] Write migration and schema tests in `tests/integration/test_migrations.py`: fresh database reaches version 1, reopening is idempotent, backup is created before migration, failed migration rolls back, unknown future version is refused, CHECK constraints reject invalid enums/ranges, foreign keys are enforced, and the partial unique open-session index rejects a second open session.
- [X] T027 [P] Write repository constraint and cascade tests in `tests/integration/test_repository.py`: NOT NULL/CHECK violations, session delete cascades to samples/gaps/checkpoints/drop events, and connection delete is restricted while sessions exist.
- [X] T028 [P] Write clock tests in `tests/unit/test_clock.py`: monotonic and boottime progression, wall-clock change isolation, and injected suspend-style jumps.
- [X] T029 Configure headless GTK test support in `tests/conftest.py` and `tests/ui/conftest.py` so UI tests run under `xvfb-run`; optional smoke tests may skip when no display is available, but the required gates T139 and T141–T143 MUST fail when `xvfb` is unavailable in CI.
- [X] T030 Add fixture data files in `tests/fixtures/networkmanager/*.json` and `tests/fixtures/counters/*.csv` for recorded D-Bus snapshots and scripted counter sequences.

**Checkpoint**: Foundation ready. Schema, repositories, fakes, and test harness are complete; user-story work may begin.

---

## Phase 3: User Story 1 - Monitor a Live Data Session (Priority: P1) 🎯 MVP

**Goal**: Start and stop a session, show live downloaded/uploaded/total GB, download/upload Mbps, duration, and state, with 1 Hz sampling, 3-second display and 60-second evaluation windows, and 30-second checkpoints.

**Independent Test**: On a machine with a designated connection, start a session, generate known traffic, verify totals and speeds track the reference, duration advances, values freeze on stop, and a session row plus samples/checkpoints exist in SQLite.

### Tests for User Story 1 (REQUIRED)

- [X] T031 [P] [US1] Write unit tests for measurement deltas, 3-second and 60-second rolling windows, zero-traffic behavior, and elapsed-time conversion in `tests/unit/test_measurement.py`.
- [X] T032 [P] [US1] Write unit tests for counter resets, wraps, discontinuities, and gap recording in `tests/unit/test_counter_continuity.py`.
- [X] T033 [P] [US1] Write integration tests for session start/stop totals, duration, immediate freeze, and 30-second checkpoint writes in `tests/integration/test_session_service.py`.
- [X] T034 [P] [US1] Write contract tests for the sysfs counter adapter failure modes in `tests/integration/test_traffic_source.py`: missing file, permission denied, malformed value, I/O error, and interval greater than 5 seconds.

### Implementation for User Story 1

- [X] T035 [P] [US1] Implement `src/mobile_data_monitor/domain/measurement.py`: byte deltas, 3-second display window, 60-second evaluation window, idle-sample exclusion, and reset/discontinuity handling.
- [X] T036 [P] [US1] Implement `src/mobile_data_monitor/services/traffic_source.py` per `contracts/traffic-counters.md`: sysfs paths, typed failures, read cadence, and byte-to-Mbps derivation.
- [X] T037 [US1] Implement `src/mobile_data_monitor/services/session_service.py`: start/stop, cumulative totals, duration, the in-memory 1 Hz display tick (never persisted), transactional 60-second `usage_samples` writes, and transactional 30-second `session_checkpoints` writes. The checkpoint is the recovery record; "last uncommitted sample" in the recovery guarantee means the 60-second usage sample, so recovery loss stays within the 30-second checkpoint interval.
- [X] T038 [P] [US1] Implement minimal designation persistence in `src/mobile_data_monitor/services/repository.py` using `data-model.md` `app_settings.key` and `app_settings.value`, and associate sessions through `data-model.md` `sessions.connection_id`.
- [X] T039 [US1] Implement `src/mobile_data_monitor/ui/dashboard_view.py` showing downloaded GB, uploaded GB, total GB, download/upload Mbps, duration, and idle/monitoring state.
- [X] T040 [P] [US1] Implement the GTK application shell in `src/mobile_data_monitor/app.py`, `src/mobile_data_monitor/__main__.py`, and `src/mobile_data_monitor/ui/main_window.py`.
- [X] T041 [P] [US1] Implement the dark, minimal theme in `src/mobile_data_monitor/ui/style.css` and load it from `src/mobile_data_monitor/app.py`.
- [X] T042 [US1] Wire the single 1 Hz `GLib.timeout_add` timer to `SessionService` and UI refresh in `src/mobile_data_monitor/app.py`, stopping the timer when no session is active.
- [X] T043 [US1] Add dashboard error and empty states in `src/mobile_data_monitor/ui/dashboard_view.py` for no connection, measurement failure, and disk-write failure.

**Checkpoint**: User Story 1 is fully functional and independently testable; this is the MVP increment.

---

## Phase 4: User Story 2 - Review Saved Session History (Priority: P2)

**Goal**: Persist completed sessions automatically, show them newest-first, open a session's full details, and delete a session with confirmation.

**Independent Test**: Complete several sessions, restart the app, confirm each appears once with unchanged values, open details, and delete one with cascade removal from history and statistics.

### Tests for User Story 2 (REQUIRED)

- [X] T044 [P] [US2] Write integration tests for automatic save, reverse-chronological ordering, detail values, and persistence across reopen in `tests/integration/test_history.py`.
- [X] T045 [P] [US2] Write integration tests for deletion confirmation, cascade removal, and statistics invalidation in `tests/integration/test_session_deletion.py`.

### Implementation for User Story 2

- [X] T046 [P] [US2] Implement history list and detail queries in `src/mobile_data_monitor/services/repository.py` using `data-model.md` `sessions.started_at_utc`, `sessions.ended_at_utc`, and `sessions.state`.
- [X] T047 [US2] Implement `src/mobile_data_monitor/ui/history_view.py` with a reverse-chronological, paginated, virtualized session list (`Gtk.ListView` plus a paged `Gio.ListModel` backed by bounded SQL `LIMIT`/`OFFSET` queries), summary columns, and an empty state, so a 10,000-session history is never materialized in memory at once.
- [X] T048 [US2] Implement the session detail panel in `src/mobile_data_monitor/ui/history_view.py` showing timestamps, duration, totals, connection, interruption status, gaps, and drop events.
- [X] T049 [US2] Implement the delete-session flow with confirmation in `src/mobile_data_monitor/ui/history_view.py` and `src/mobile_data_monitor/services/session_service.py`.
- [X] T050 [US2] Integrate History navigation into `src/mobile_data_monitor/ui/main_window.py`.
- [X] T051 [US2] Add the close-during-active-session warning and save-before-exit flow in `src/mobile_data_monitor/app.py`.

**Checkpoint**: User Stories 1 and 2 work independently; history survives restarts.

---

## Phase 5: User Story 3 - Measure Only the Phone Hotspot (Priority: P3)

**Goal**: Discover NetworkManager connections, require explicit hotspot designation, suggest plausible hotspots without auto-selecting, count only the designated connection, and handle disconnect/reconnect and default-route changes without cross-connection mixing.

**Independent Test**: With hotspot and fiber active simultaneously, designate the hotspot and generate traffic on both; only hotspot counters are counted. Disconnect the hotspot, confirm pause and no fallback, reconnect the same identity, and confirm resume with unchanged totals; a different connection stays paused until confirmation.

### Tests for User Story 3 (REQUIRED)

- [X] T052 [P] [US3] Write unit tests for connection identity normalization (UUID lowercase, exact SSID UTF-8, delimiter escaping, uppercase colon-separated BSSID, omitted nulls), matching order, provisional-key collision handling, ambiguity handling, and rejection of interface-name-only identity in `tests/unit/test_connection_identity.py`.
- [X] T053 [P] [US3] Write contract tests for NetworkManager property mapping using recorded fixtures in `tests/integration/test_network_manager_contract.py`.
- [X] T054 [P] [US3] Write integration tests for hotspot-plus-fiber isolation, no counter summing, and host-scope-only counting in `tests/integration/test_connection_isolation.py`.
- [X] T055 [P] [US3] Write integration tests for default-route changes, disconnect/pause, same-identity resume, different-identity confirmation, and the 2-second loss-visibility target in `tests/integration/test_connection_outages.py`.

### Implementation for User Story 3

- [X] T056 [P] [US3] Implement the read-only NetworkManager D-Bus adapter in `src/mobile_data_monitor/services/network_manager.py` per `contracts/network-manager.md` using `Gio.DBusProxy`, properties, and signals.
- [X] T057 [P] [US3] Implement composite identity and matching in `src/mobile_data_monitor/services/repository.py` using `data-model.md` `connections.identity_key`, `connections.nm_uuid`, `connections.ssid`, `connections.bssid`, and `connections.interface_name`. Normalize UUIDs to lowercase, keep SSIDs as exact UTF-8, percent-encode `%`/`|`/`:` delimiters, uppercase colon-separated BSSIDs, omit null components, apply the documented UUID+SSID → SSID+BSSID → type+name fallback order, and require explicit confirmation for provisional-key collisions or ambiguous keys.
- [X] T058 [US3] Implement advisory hotspot suggestion rules in `src/mobile_data_monitor/services/network_manager.py`: Wi-Fi only, unconfirmed labels, and no automatic start.
- [X] T059 [US3] Implement the connection selector and designation UI in `src/mobile_data_monitor/ui/dashboard_view.py` and `src/mobile_data_monitor/ui/widgets.py`.
- [X] T060 [US3] Implement connection outage detection and pause/resume orchestration in `src/mobile_data_monitor/services/session_service.py`, recording `data-model.md` `session_gaps.kind` for `connection`, `recovery`, `suspend`, and `counter_reset` events, plus `session_gaps.started_at_utc`, `session_gaps.ended_at_utc`, and `session_gaps.duration_seconds`. A `counter_reset` gap records the reset with zero duration. A `connection` outage or `suspend` gap is visible and excluded from usage attribution, but session duration continues to follow wall-clock elapsed time; only `recovery` gaps are excluded from duration.
- [X] T061 [US3] Implement mid-session connection change confirmation and session-detail recording in `src/mobile_data_monitor/services/session_service.py`.
- [X] T062 [US3] Implement the default-route warning and excluded-connection indicators in `src/mobile_data_monitor/ui/dashboard_view.py`.
- [X] T063 [US3] Enforce host-scope copy and exclude wired, VPN, virtual, bridge, and loopback interfaces from hotspot candidacy in `src/mobile_data_monitor/services/network_manager.py` and `src/mobile_data_monitor/ui/dashboard_view.py`.
- [X] T064 [US3] Persist and refresh connection metadata in `src/mobile_data_monitor/services/repository.py` using `data-model.md` `connections.display_name`, `connections.first_seen_at_utc`, `connections.last_seen_at_utc`, `connections.created_at_utc`, and `connections.updated_at_utc`.
- [X] T065 [US3] Add a low-frequency, session-only reconciliation fallback and a window-focus refresh in `src/mobile_data_monitor/services/network_manager.py`, with no idle busy loop.

**Checkpoint**: Only the designated hotspot is measured; fiber, VPN, and other connections are excluded; reconnects and route changes are handled safely.

---

## Phase 6: User Story 4 - Filter Statistics by Day, Week, and Month (Priority: P4)

**Goal**: Show day/week/month totals, session counts, and monitored duration with previous/next navigation, correct boundary attribution, and empty states.

**Independent Test**: Create sessions across days, weeks, and months including one crossing midnight; select each period and verify aggregates, Monday week starts, local time zone, and boundary attribution.

### Tests for User Story 4 (REQUIRED)

- [X] T066 [P] [US4] Write integration tests for day/week/month aggregation, Monday week start, local time zone, midnight attribution, and empty periods in `tests/integration/test_statistics.py`.
- [X] T067 [P] [US4] Write integration tests for period navigation and statistics refresh after stop, recover, and delete in `tests/integration/test_statistics_refresh.py`.

### Implementation for User Story 4

- [X] T068 [P] [US4] Implement SQL day/month aggregation and Python ISO-week grouping in `src/mobile_data_monitor/services/repository.py`.
- [X] T069 [US4] Implement the period filter model and previous/next range helpers in `src/mobile_data_monitor/domain/periods.py`.
- [X] T070 [US4] Implement statistics summary cards and day/week/month controls in `src/mobile_data_monitor/ui/history_view.py`.
- [X] T071 [US4] Implement zero-usage and empty-period rendering in `src/mobile_data_monitor/ui/history_view.py`.
- [X] T072 [US4] Integrate statistics refresh events from session stop, recovery, and deletion in `src/mobile_data_monitor/services/session_service.py` and `src/mobile_data_monitor/ui/history_view.py`.
- [X] T073 [US4] Add timezone and boundary conversion helpers using `zoneinfo` in `src/mobile_data_monitor/domain/units.py` and use them in period queries.

**Checkpoint**: Period statistics are correct at boundaries and refresh without an app restart.

---

## Phase 7: User Story 5 - Export Statistics to CSV (Priority: P5)

**Goal**: Export filtered or full history to an atomic CSV file with labeled units and spreadsheet compatibility.

**Independent Test**: Export a filtered view and full history, open both in two spreadsheet applications, and verify row counts, columns, units, and values match the app with no partial file on failure.

### Tests for User Story 5 (REQUIRED)

- [X] T074 [P] [US5] Write unit tests for CSV headers, unit labels, UTF-8 BOM, delimiter, decimal GB conversion, and duration formatting in `tests/unit/test_csv_export.py`.
- [X] T075 [P] [US5] Write integration tests for filtered versus full export in `tests/integration/test_export_service.py`: filtered rows use period-attributed values, a session crossing midnight yields in-period values that sum to the period total, duration excludes recovery gaps but retains connection/suspend time, drop events are counted by in-period start time, full-history rows use whole-session values, `scope`/`period_key` are correct, `active`/`interrupted`/`completed`/`recovered` states all export with correct status, open sessions have an empty end timestamp, plus overwrite confirmation, atomic replacement, simulated write-failure cleanup, and no database mutation.

### Implementation for User Story 5

- [X] T076 [P] [US5] Implement `src/mobile_data_monitor/services/export_service.py` per `contracts/csv-export.md`: `utf-8-sig`, streaming rows, temporary file, flush/fsync, `os.replace`, and failure cleanup.
- [X] T077 [US5] Implement export row selection and value mapping in `src/mobile_data_monitor/services/export_service.py` and `src/mobile_data_monitor/services/repository.py` per `contracts/csv-export.md`: filtered exports select sessions with at least one in-period sample and emit period-attributed values derived from `usage_samples`, with `scope=period` and a `period_key`; duration is the session duration intersected with the period excluding recovery gaps; drop events are counted by `started_at_utc` inside the period; full-history exports emit whole-session values with `scope=session` and an empty `period_key`; all four session states are exported; open sessions emit an empty ended timestamp.
- [X] T078 [US5] Implement the native GTK file chooser, overwrite confirmation, and success/error reporting in `src/mobile_data_monitor/ui/history_view.py`.
- [X] T079 [US5] Add large-history progress reporting and cancellation-safe cleanup in `src/mobile_data_monitor/services/export_service.py` and `src/mobile_data_monitor/ui/history_view.py`.
- [X] T080 [US5] Add a 12-month export performance test under 5 seconds in `tests/integration/test_export_performance.py`.
- [X] T081 [US5] Document CSV modes, the `scope`/`period_key` semantics, column meanings, units, and all session states in `docs/csv-export.md`; T121 links to it rather than duplicating the schema.

**Checkpoint**: CSV export is complete, atomic, offline, and verified.

---

## Phase 8: User Story 6 - Recover an Interrupted Session (Priority: P6)

**Goal**: Detect an uncleanly ended session at startup and offer Resume or Finalize, excluding the recovery gap and losing at most 30 seconds of usage.

**Independent Test**: Start a session, terminate abruptly, relaunch, choose Resume and then Finalize in separate runs; verify no duplicate totals, gap exclusion, checkpoint-based finalization, and no prompt after a clean stop.

### Tests for User Story 6 (REQUIRED)

- [X] T082 [P] [US6] Write unit tests for interrupted-session detection and recovery-gap math in `tests/unit/test_recovery.py`.
- [X] T083 [P] [US6] Write integration tests for resume, finalize, no double counting, at most 30 seconds lost, gap excluded from duration, and no prompt after a clean stop in `tests/integration/test_recovery_service.py`.
- [X] T084 [P] [US6] Write an integration test for counter re-baselining after downtime in `tests/integration/test_recovery_counters.py`.

### Implementation for User Story 6

- [X] T085 [US6] Implement `src/mobile_data_monitor/services/recovery_service.py` to detect `active` sessions on startup and mark them `interrupted` per `data-model.md` `sessions.state`.
- [X] T086 [US6] Implement the Resume flow with gap recording and counter re-baseline in `src/mobile_data_monitor/services/recovery_service.py` and `src/mobile_data_monitor/services/session_service.py`, using `data-model.md` `sessions.recovery_gap_seconds` and `session_checkpoints.session_id`.
- [X] T087 [US6] Implement the Finalize flow ending at the last checkpoint and marking the session `recovered` in `src/mobile_data_monitor/services/recovery_service.py`.
- [X] T088 [US6] Implement the recovery prompt UI with Resume and Finalize choices in `src/mobile_data_monitor/ui/recovery_dialog.py`, and open it from `src/mobile_data_monitor/ui/main_window.py`.
- [X] T089 [US6] Harden checkpoint write/read and crash-safe cleanup in `src/mobile_data_monitor/services/session_service.py` and `src/mobile_data_monitor/services/repository.py`, including persistence of `counter_reset` and `suspend` gap kinds and an assertion that a simulated crash loses at most the current 30-second checkpoint interval of usage.
- [X] T090 [US6] Add recovery scenarios and expected outcomes to `docs/testing.md`.

**Checkpoint**: Recovery works after abrupt termination and reboot, with gap visibility and no double counting.

---

## Phase 9: User Story 7 - Configure Usage Alerts (Priority: P7)

**Goal**: Create, edit, enable, disable, and delete alert rules and deliver at most one local notification per rule per period.

**Independent Test**: Create rules for different periods, cross a threshold, verify one local notification within 10 seconds, no repeat in the same period, persistence across restart, and an in-app indication (not a repeat notification) when a threshold was crossed while closed.

### Tests for User Story 7 (REQUIRED)

- [X] T091 [P] [US7] Write unit tests for period keys and threshold evaluation in `tests/unit/test_alert_rules.py`.
- [X] T092 [P] [US7] Write integration tests for rule CRUD, persistence, once-per-period behavior, disabled rules, no-rules behavior, and app-closed catch-up in `tests/integration/test_alert_service.py`.
- [X] T093 [P] [US7] Write contract tests for the local notification sender and once-per-period notification IDs in `tests/integration/test_notifications.py`.

### Implementation for User Story 7

- [X] T094 [P] [US7] Implement alert rule domain logic and period keys in `src/mobile_data_monitor/domain/alert_rules.py`.
- [X] T095 [US7] Implement `src/mobile_data_monitor/services/alert_service.py` with in-memory period totals seeded from SQLite and at-most-5-second evaluation.
- [X] T096 [US7] Implement `src/mobile_data_monitor/services/notification_service.py` using `Gio.Notification` and `Gtk.Application.send_notification` for usage alerts, suspected speed drops with standardized "Suspected speed drop" wording, once-per-session recovery prompts (`recovery-<session_id>`), and once-per-outage connection-lost notifications (`connection-lost-<session_id>`), with an in-app fallback, per `contracts/notifications.md`.
- [X] T097 [US7] Implement the alert rule editor and event list in `src/mobile_data_monitor/ui/alerts_view.py`.
- [X] T098 [US7] Implement the app-closed exceeded-rule indicator on startup in `src/mobile_data_monitor/services/alert_service.py` and `src/mobile_data_monitor/ui/alerts_view.py`.
- [X] T099 [US7] Persist alert rules and events through `src/mobile_data_monitor/services/repository.py` using `data-model.md` `alert_rules.period`, `alert_rules.enabled`, `alert_rules.last_notified_period_key`, `alert_events.period_key`, and `alert_events.usage_bytes`, updating `last_notified_period_key` atomically with the event insert so a repeated evaluation cannot notify twice in the same period.

**Checkpoint**: Alerts are local-only, once-per-period, persistent, and never flood the user.

---

## Phase 10: User Story 8 - Detect Significant Speed Drops (Priority: P8)

**Goal**: Learn a per-connection baseline, detect sustained drops during continuous active transfer, record suspected events with link-quality context, and notify once.

**Independent Test**: Establish a baseline with at least 10 minutes of stable traffic, constrain the link below 50% for 2 minutes, verify one suspected event and notification; a 30-second dip, idle link, and sparse traffic produce no event; a new event requires recovery.

### Tests for User Story 8 (REQUIRED)

- [X] T100 [P] [US8] Write unit tests for baseline warm-up median, at least 10 minutes of observations, upward-only adaptation, freeze-during-drop, and recalibration in `tests/unit/test_baseline.py`.
- [X] T101 [P] [US8] Write unit tests for drop detection at 50%/2 minutes during continuous transfer, brief dips, idle periods, and sparse traffic in `tests/unit/test_speed_drop_detection.py`.
- [X] T102 [P] [US8] Write integration tests for one event per degradation, recovery before a new event, the suspected label, and one notification in `tests/integration/test_drop_events.py`.
- [X] T103 [P] [US8] Write integration tests for link-quality context present and unavailable in `tests/integration/test_drop_link_quality.py`.

### Implementation for User Story 8

- [X] T104 [P] [US8] Implement baseline estimation in `src/mobile_data_monitor/domain/baseline.py`: 10-minute median warm-up, upward-only adaptation, freeze during a suspected drop, and recalibration.
- [X] T105 [P] [US8] Implement the suspected drop detector in `src/mobile_data_monitor/domain/baseline.py`: 60-second rolling average, configurable percentage/duration (defaults 50%/2 minutes), and continuous-active-transfer criterion.
- [X] T106 [US8] Persist baselines and drop events through `src/mobile_data_monitor/services/repository.py` using `data-model.md` `speed_baselines.mbps`, `speed_baselines.observation_seconds`, `speed_baselines.sample_count`, `speed_drop_events.observed_mbps`, `speed_drop_events.baseline_mbps`, `speed_drop_events.cycle_usage_bytes`, and `speed_drop_events.status`.
- [X] T107 [US8] Integrate baseline and drop evaluation into `src/mobile_data_monitor/services/session_service.py` at 60-second sample boundaries.
- [X] T108 [US8] Add baseline status, observation count, and suspected-drop indicator to `src/mobile_data_monitor/ui/dashboard_view.py`.
- [X] T109 [US8] Wire suspected-drop notifications through `src/mobile_data_monitor/services/notification_service.py` with standardized "suspected" wording, one notification per event, and a transactional `speed_drop_events.notified_at_utc` update after sending so a restart cannot re-notify the same event.
- [X] T110 [US8] Implement the user baseline recalibration action in `src/mobile_data_monitor/ui/settings_dialog.py`, invoked from `src/mobile_data_monitor/ui/dashboard_view.py`.
- [X] T111 [US8] Read and persist link-quality context from the NetworkManager access-point `Strength` property when available, showing "unavailable" otherwise.

**Checkpoint**: Sustained drops are detected and labeled suspected; brief dips, idle periods, and sparse traffic are ignored.

---

## Phase 11: User Story 9 - Correlate Speed Drops with Cumulative Usage (Priority: P9)

**Goal**: Show cumulative cycle usage, list each suspected drop, and present an observed usage range and median only when at least three events exist.

**Independent Test**: Configure a cycle start, seed at least three drop events at known usage levels, verify each event and the labeled estimate; with fewer than three events, verify the insufficient-data state; reset the cycle and verify history is preserved.

### Tests for User Story 9 (REQUIRED)

- [X] T112 [P] [US9] Write unit tests for cumulative cycle usage, min-max range, median, and insufficient-data behavior in `tests/unit/test_correlation.py`.
- [X] T113 [P] [US9] Write integration tests for cycle start/reset preserving history, month-length clamping, anchor-date changes, boundary calculation across month ends, event listing, and at-least-three versus fewer-than-three events in `tests/integration/test_correlation_service.py`.
- [X] T114 [P] [US9] Write an integration test for deleting a drop event and falling back to the insufficient-data state in `tests/integration/test_correlation_deletion.py`.

### Implementation for User Story 9

- [X] T115 [P] [US9] Implement correlation calculations in `src/mobile_data_monitor/domain/correlation.py`: observed range, median, sample count, estimate labeling, and no estimate below three events.
- [X] T116 [US9] Implement usage cycle configuration and reset in `src/mobile_data_monitor/services/repository.py` and `src/mobile_data_monitor/services/session_service.py` using `data-model.md` `usage_cycles.start_day`, `usage_cycles.anchor_date`, and `usage_cycles.reset_at_utc`. Accept start days 1–31, clamp the boundary to the last day of shorter months (for example, 31 becomes 30 in April and 28/29 in February), apply the documented current/previous-month boundary search, set `anchor_date` when `start_day` changes, and never delete sessions or samples on reset.
- [X] T117 [US9] Implement the cumulative cycle usage query in `src/mobile_data_monitor/services/repository.py` using `data-model.md` `usage_samples.rx_delta_bytes` and `usage_samples.tx_delta_bytes`.
- [X] T118 [US9] Implement `src/mobile_data_monitor/ui/correlation_view.py` listing events and showing observed range, median, sample count, estimate label, and insufficient-data state.
- [X] T119 [US9] Implement cycle start and reset controls in `src/mobile_data_monitor/ui/settings_dialog.py`.
- [X] T120 [US9] Integrate correlation navigation and refresh after new drop events in `src/mobile_data_monitor/ui/main_window.py`.

**Checkpoint**: Correlation never invents an estimate, never requires a known FUP limit, and preserves history on reset.

---

## Phase 12: Polish & Cross-Cutting Concerns

**Purpose**: Documentation, packaging, automated resource/performance verification, privacy auditing, and final validation.

### Documentation and Packaging

- [X] T121 [P] Complete `README.md`: features, architecture summary, non-root and offline/privacy guarantees, install/run/test commands, resource budgets, a CSV schema summary that links to `docs/csv-export.md`, and troubleshooting.
- [X] T122 [P] Complete `docs/architecture.md`: layered modules, data flow, measurement and persistence decisions, and constitution principle mapping.
- [X] T123 [P] Complete `docs/testing.md`: offline test strategy, fakes/fixtures, `xvfb-run` usage, and traceability to measurement, counter, migration, recovery, isolation, and drop-detection tests.
- [X] T124 [P] Create `data/io.github.mobiledatamonitor.MobileDataMonitor.desktop` with the application ID, `Exec=mobile-data-monitor`, icon name, categories, and `StartupWMClass`.
- [X] T125 [P] Create `data/icons/hicolor/scalable/apps/io.github.mobiledatamonitor.MobileDataMonitor.svg` as a simple scalable app icon.
- [X] T126 [P] Create Debian packaging scaffolding in `packaging/debian/`: `control` (Python 3, `python3-gi`, `gir1.2-gtk-4.0`, `network-manager`, `libsqlite3-0`), `rules`, `install`, `postrm`, `changelog`, and `copyright`; `postrm` MUST remove only package-owned program/desktop/icon files and MUST NOT delete `$XDG_DATA_HOME/mobile-data-monitor/` user data.
- [ ] T127 Build and validate a `.deb` from `packaging/debian/` if `dpkg-buildpackage` tooling is available; otherwise document the run-from-source installation path and the exact blocker in `README.md`.

### Automated Resource, Privacy, and Performance Verification

- [X] T128 [P] Implement real-process resource-budget verification in `tests/integration/test_resource_budget.py` using only the standard library (`/proc/<pid>/status`, `/proc/<pid>/stat`, `time.monotonic`): add a test-only fake-adapter selection flag in `src/mobile_data_monitor/app.py`, launch the actual `python -m mobile_data_monitor` GTK process under `xvfb-run` with that flag, run a representative monitoring session for at least 60 seconds, and assert at most 200 MB RSS, at most 2% average CPU while monitoring, and at most 1% average CPU while idle. If a stable real-process harness is impossible in a given environment, the test MUST fail (not skip) and the blocker MUST be recorded in `docs/validation-results.md`; a fake-sampler measurement alone is not accepted as evidence.
- [X] T129 [P] Implement the 12-month and 10,000-session statistics benchmark in `tests/integration/test_statistics_performance.py`, asserting day/week/month queries complete in under 2 seconds.
- [X] T130 [P] Implement the offline/privacy test in `tests/integration/test_offline_privacy.py`: assert no outbound sockets are opened during a fake session, no telemetry/update client exists, and only local D-Bus/sysfs access is used.
- [X] T131 [P] Implement storage-permission tests in `tests/integration/test_storage_permissions.py`, asserting the data directory is `0700` and the database file is `0600`.

### Final Validation

- [X] T132 Run the full offline suite with `pytest -q` and the UI tests with `xvfb-run -a pytest -q tests/ui`; fix all failures and confirm no test requires root, NetworkManager, a real hotspot, or a physical phone; record the run in `docs/validation-results.md`.
- [ ] T133 Execute `specs/001-mobile-data-usage-monitor/quickstart.md` scenarios A–J on Ubuntu 22.04 or 24.04 and record results in `docs/validation-results.md`.
- [X] T134 Perform the final privacy and privilege audit and record evidence in `docs/privacy-audit.md`: confirm no telemetry, no external services, no privileged operations, no packet capture, and no data outside the XDG data directory.
- [X] T135 Record final RAM/CPU and performance sign-off for the reference Ubuntu LTS machine in `README.md` or `docs/validation-results.md`.
- [X] T136 Review `specs/001-mobile-data-usage-monitor/checklists/reliability.md` against implementation evidence; record findings and any requirement corrections, but do not modify reviewer-owned checkbox markers.

---

## Phase 13: Remediation Quality Gates (Constitution and Coverage Closure)

**Purpose**: Close the HIGH/MEDIUM findings from `/speckit.analyze` with explicit, executable tasks and requirement references. Each task cites the requirement or constitution principle it verifies so traceability does not rely on keyword inference.

- [X] T137 [P] Add point-of-definition docstrings to every public module, class, and function in `src/mobile_data_monitor/domain/`, `src/mobile_data_monitor/services/`, and `src/mobile_data_monitor/ui/`, and add `tests/unit/test_docstrings.py` using `inspect` to assert every public object exported by those packages has a non-empty docstring (Constitution Principle III, finding C1).
- [X] T138 [P] Add `tests/integration/test_totals_reproducibility.py`: recompute each completed session's downloaded and uploaded bytes from persisted `usage_samples` cumulative counters minus recorded gap intervals, then assert equality with `sessions.rx_bytes`, `sessions.tx_bytes`, and the statistics/CSV values after reopening the database (Constitution Principle VI, FR-019, FR-023, SC-014, finding C2).
- [X] T139 [P] Add `tests/ui/test_history_pagination.py`: seed 10,000 sessions, open History under `xvfb`, assert only a bounded page is queried and rendered, scrolling/paging reaches the oldest session, and process RSS stays at or below 200 MB (Constitution Principles II and VII, FR-020, FR-069, SC-003, finding C3).
- [X] T140 [P] Add `tests/integration/test_packaging_uninstall.py` to inspect `packaging/debian/postrm` and assert package removal deletes only package-owned program/desktop/icon paths and preserves `$XDG_DATA_HOME/mobile-data-monitor/`; implement the explicit-confirmation "Delete all local data" action in `src/mobile_data_monitor/ui/settings_dialog.py` with `tests/integration/test_delete_all_data.py` asserting every application table is cleared and nothing outside the data directory is touched; document removal/purge behavior in `docs/package.md` (FR-022, Constitution packaging constraint, finding C4).
- [X] T141 [P] Add `tests/ui/test_accessibility.py`: compute WCAG 2.1 AA contrast for every foreground/background pair in `src/mobile_data_monitor/ui/style.css` and verify primary controls are reachable and operable by keyboard without a pointer (FR-064, SC-001, finding G1).
- [X] T142 [P] Add `tests/ui/test_interaction_budget.py`: starting from the Dashboard, assert start, stop, connection selection, History, statistics filter, CSV export, alert configuration, and correlation are each reachable within three interactions (FR-063, SC-001, finding G2).
- [X] T143 [P] Add `tests/ui/test_responsive_layout.py`: resize the main window to 1024×600 and assert no control is clipped, labels reflow, and all primary views remain usable; verify a larger resize restores the layout (FR-062, finding G3).
- [X] T144 [P] Add `tests/integration/test_measurement_accuracy.py`: drive the fake traffic source with a scripted 10-minute reference transfer and assert measured downloaded/uploaded totals and live speeds stay within ±2% of the reference for the continuous interval (FR-008, SC-002, finding G4).
- [X] T145 [P] Add `tests/integration/test_history_load_performance.py`: with 10,000 seeded sessions, assert the complete session count is available and the first History page renders within 2 seconds, and that the full set remains correct after restart (FR-020, SC-003, finding G5).
- [X] T146 [P] Add `tests/integration/test_gap_kinds.py`: persist and read `connection`, `recovery`, `suspend`, and `counter_reset` gaps; assert `counter_reset` has zero duration, `connection` and `suspend` gaps are visible and excluded from usage attribution while remaining part of wall-clock session duration, `recovery` gaps are excluded from both duration and usage attribution, and every gap duration matches its timestamps within one second (FR-014, FR-019, FR-060, finding G6).
- [X] T147 [P] Add `tests/integration/test_recovery_and_outage_notifications.py`: assert one `recovery-<session_id>` notification per unfinished session and one `connection-lost-<session_id>` notification per outage, with no duplicates on repeated checks and an in-app fallback when desktop notifications are unavailable (FR-014, FR-038, FR-057, SC-015, finding G7).
- [X] T148 Add database failure-mode handling and tests: a missing, unreadable, or corrupt database reports the problem, avoids overwriting recoverable data, and offers a fresh start only after explicit confirmation; a full disk or read-only data location continues in memory, warns that saving is failing, and marks the session accordingly, in `src/mobile_data_monitor/services/repository.py`, `src/mobile_data_monitor/services/session_service.py`, and `tests/integration/test_database_failure_modes.py` (FR-018, FR-019, FR-035, finding G8).
- [X] T149 [P] Add settings validation and tests in `src/mobile_data_monitor/services/settings_service.py` and `tests/integration/test_settings_validation.py`: validate `designated_connection_id` against existing connections, `drop_threshold_percent` within 10–90, `drop_duration_seconds` within 60–600, `window_width` at least 1024, `window_height` at least 600, and `show_all_interfaces` as `0`/`1`, rejecting invalid persisted values with a visible error (FR-010, FR-045, FR-046, finding G9).
- [X] T150 [P] Add `tests/integration/test_data_integrity.py` for cross-field rules: gap duration matches timestamps, sample deltas sum to no more than session totals with residual explained by gaps, session byte totals are monotonic, and a speed baseline exists before a drop event references it (FR-019, FR-023, FR-048, finding G10).
- [X] T151 [P] Implement the advanced "show all interfaces" option with an explicit warning in `src/mobile_data_monitor/ui/settings_dialog.py` and `src/mobile_data_monitor/services/network_manager.py`, defaulting off and never changing hotspot-only counting; add coverage in `tests/ui/test_connection_selector.py` (FR-009, FR-011, FR-013, contracts/network-manager.md, finding G11).
- [X] T152 [P] Add `tests/ui/test_monitoring_continuity.py` and `tests/ui/test_connection_warning.py`: assert monitoring and live updates continue while the window is minimized or unfocused, and starting without a designated hotspot shows the explicit-choice warning and does not auto-count (FR-007, FR-012, finding G12).
- [X] T153 [P] Add `tests/integration/test_period_boundary_samples.py`: a 60-second sample spanning midnight is attributed to its `sampled_at_utc` period, sessions crossing day/week/month boundaries produce period rows that sum to the period total, and filtered CSV matches those rows (FR-028, FR-031, SC-006, finding I4).
- [X] T154 [P] Create `docs/traceability.md` mapping every `FR-001`–`FR-069` and `SC-001`–`SC-015` to one or more task IDs, and add `tests/unit/test_traceability.py` that parses requirement IDs from `spec.md` and fails when an in-scope ID is missing from the matrix (Constitution Principle VIII, finding U2).
- [X] T155 Add the conditional synchronous-to-worker fallback: if T129/T145/T080 statistics, history, or export benchmarks exceed 200 ms, implement a short-lived read-only worker with cancellation and progress in `src/mobile_data_monitor/services/query_worker.py`, wire it from `src/mobile_data_monitor/ui/history_view.py` and `src/mobile_data_monitor/services/export_service.py`, and record the measured threshold decision in `docs/architecture.md` (FR-069, SC-003, SC-006, SC-007, finding U3).
- [X] T156 [P] Add `tests/integration/test_alert_defaults_and_designation.py`: assert no alert rules are enabled by default and no notification is sent without an enabled rule, and that deleting the active session's connection designation requires stopping first or explicit confirmation and never silently changes the counted connection (FR-010, FR-042, finding U4).
- [X] T157 [P] Add `tests/integration/test_no_false_positive_long_run.py`: simulate 24 hours of stable traffic with brief dips, idle periods, and sparse traffic, and assert no suspected drop event, no notification, and flat resource use (FR-047, FR-049, SC-009).
- [X] T158 [P] Standardize user-facing and stored terminology on "suspected speed drop" and "suspected drop" across `src/mobile_data_monitor/domain/baseline.py`, `src/mobile_data_monitor/services/notification_service.py`, `src/mobile_data_monitor/ui/dashboard_view.py`, and `contracts/notifications.md`; add a string assertion in `tests/unit/test_terminology.py` (FR-048, contracts/notifications.md, finding T2).
- [X] T159 [P] Verify the remediation artifacts stay consistent: run the traceability test, docstring test, pagination test, accuracy test, real-process resource test, and CSV boundary tests together, and record any remaining gaps in `docs/validation-results.md` without weakening a requirement (all findings).

**Checkpoint**: Every HIGH/MEDIUM analysis finding has an implementing and verifying task, and every in-scope FR/SC is traceable to at least one task.

---

## Live-Host Follow-Up Fixes

**Purpose**: Issues observed during manual testing on a real hotspot, plus persisted display-unit preferences. Newest tasks are appended after the planned phases.

- [X] T160 [US3] Replace the GTK 3-only `Gtk.MessageDialog.format_secondary_text` with the GTK 4 `secondary_text` property in `app.py` and `history_view.py`; verify the mid-session connection-change, close, overwrite, and delete dialogs construct.
- [X] T161 [US3] Treat NetworkManager connecting states and unknown states as not-disconnected so an active hotspot is recognized as available; only genuinely unavailable/disconnected states pause counting.
- [X] T162 [US3] Persist a newly designated hotspot and confirm mid-session switches without mixing counters (the `eucalipto` scenario).
- [X] T163 [US4/US8] Add persisted user-selectable volume (`GB`/`MB`/`KB`) and speed (`Mbps`/`Kbps`) display units across the dashboard, settings dialog, and app settings, defaulting to the previous behavior.
- [X] T164 [US3/US4] Add regression tests for GTK 4 dialog compatibility, layout/focus warnings, unknown-state availability, designation persistence, and unit formatting/persistence.

## Dependencies & Execution Order

### Phase Dependencies

- **Setup (Phase 1)**: No dependencies; may start immediately.
- **Foundational (Phase 2)**: Depends on Setup; BLOCKS all user stories.
- **User Stories (Phases 3–11)**: All depend on Foundational completion.
  - US1 (P1) is the MVP and should be completed first.
  - US2–US9 may proceed in priority order or in parallel by different implementers once Foundational is complete.
- **Polish (Phase 12)**: Depends on all desired user stories; documentation and packaging tasks may start once their referenced behavior exists.
- **Remediation Quality Gates (Phase 13)**: Depends on the story that owns each behavior (for example, T139/T145 on US2, T144 on US1, T146/T147 on US3/US6, T153 on US4/US5); T137–T158 may proceed in parallel with late polish once their prerequisite behavior exists, and T159 closes the phase after all gates run.

### User Story Dependencies

- **US1 (P1)**: No story dependency; establishes session measurement and persistence.
- **US2 (P2)**: May start after Foundational; integrates with US1 session records but history queries are independently testable.
- **US3 (P3)**: May start after Foundational; supplies full designation/isolation and integrates with US1's session lifecycle.
- **US4 (P4)**: May start after US2 provides session history; filtering is independently testable with seeded samples.
- **US5 (P5)**: May start after US2/US4 provide session and period data.
- **US6 (P6)**: May start after US1 provides checkpoints; recovery is independently testable with seeded `active` sessions.
- **US7 (P7)**: May start after US1/US2 provide usage and persistence; alerts are independently testable with fake totals.
- **US8 (P8)**: May start after US1 provides measurement; baseline/drop logic is independently testable with scripted counters.
- **US9 (P9)**: May start after US6/US8 provide drop events and cycle persistence; correlation is independently testable with seeded events.

### Within Each User Story

1. Write the listed tests first and confirm they fail.
2. Implement models/domain logic before services.
3. Implement services before UI wiring.
4. Integrate with earlier stories only after the story passes its own independent test.
5. Complete the story checkpoint before moving to the next priority.

### Parallel Opportunities

- All `[P]` Setup tasks (T002–T008) can run together.
- All `[P]` Foundational model, repository, test, and fixture tasks can run together once T012–T018 establish the schema.
- Test tasks within each story marked `[P]` can run together before implementation.
- Independent domain modules (measurement, traffic source, baseline, correlation) can be built in parallel.
- Different user stories can be staffed in parallel after Foundational; shared-file edits (for example, `services/repository.py`, `ui/dashboard_view.py`) must be sequenced.

---

## Parallel Example: User Story 3

```text
Task: "Write unit tests for connection identity matching in tests/unit/test_connection_identity.py"
Task: "Write NetworkManager contract tests in tests/integration/test_network_manager_contract.py"
Task: "Write connection isolation tests in tests/integration/test_connection_isolation.py"
Task: "Write connection outage tests in tests/integration/test_connection_outages.py"
```

After the tests fail as expected, build the adapter and identity matching in separate files before wiring the dashboard.

---

## Implementation Strategy

### MVP First (User Story 1 Only)

1. Complete Phase 1 and Phase 2.
2. Complete Phase 3 (US1).
3. Run T031–T034 and the US1 independent test.
4. Stop, validate live measurement, and demo if ready.

### Incremental Delivery

1. Foundation → US1 (MVP) → validate.
2. US2 history → US3 isolation → US4 filters → US5 export.
3. US6 recovery → US7 alerts → US8 drop detection → US9 correlation.
4. Polish: documentation, packaging, resource/privacy verification, quickstart scenarios.
5. Remediation gates: run T137–T159, confirm docstrings, reproducibility, pagination, accuracy, accessibility, notification, failure-mode, and traceability tests pass.

Each increment must keep earlier stories passing and preserve offline, unprivileged operation.

---

## Requirement Traceability

This table is the authoritative requirement-to-task map for the tasks in this file. T154 expands it into `docs/traceability.md` and adds a check that fails when an in-scope requirement is absent.

| Requirement | Task IDs |
|---|---|
| FR-001 | T039, T040, T041 |
| FR-002 | T039, T040 |
| FR-003 | T039, T042 |
| FR-004 | T039, T043 |
| FR-005 | T039 |
| FR-006 | T039, T043 |
| FR-007 | T042, T152 |
| FR-008 | T031, T144 |
| FR-009 | T056, T058, T059 |
| FR-010 | T038, T059, T156 |
| FR-011 | T058, T059, T151 |
| FR-012 | T059, T152 |
| FR-013 | T054, T060, T063 |
| FR-014 | T055, T060, T147 |
| FR-015 | T061 |
| FR-016 | T062 |
| FR-017 | T063 |
| FR-018 | T037, T089, T148 |
| FR-019 | T033, T086, T146, T150 |
| FR-020 | T046, T047, T139, T145 |
| FR-021 | T048 |
| FR-022 | T045, T049, T140 |
| FR-023 | T044, T138 |
| FR-024 | T130 |
| FR-025 | T066, T070 |
| FR-026 | T069, T070 |
| FR-027 | T066, T068 |
| FR-028 | T066, T068, T153 |
| FR-029 | T066, T072 |
| FR-030 | T071 |
| FR-031 | T076, T077 |
| FR-032 | T074, T075, T077 |
| FR-033 | T074, T076 |
| FR-034 | T078 |
| FR-035 | T075, T076 |
| FR-036 | T094, T097, T099 |
| FR-037 | T094, T097 |
| FR-038 | T095, T096 |
| FR-039 | T091, T092, T095 |
| FR-040 | T092, T098, T099 |
| FR-041 | T093, T096, T130 |
| FR-042 | T092, T156 |
| FR-043 | T100, T104 |
| FR-044 | T100, T104 |
| FR-045 | T110, T149 |
| FR-046 | T101, T105 |
| FR-047 | T101, T157 |
| FR-048 | T102, T106, T158 |
| FR-049 | T102, T105, T157 |
| FR-050 | T116, T119 |
| FR-051 | T113, T116 |
| FR-052 | T117 |
| FR-053 | T118 |
| FR-054 | T112, T115, T118 |
| FR-055 | T113, T118 |
| FR-056 | T085 |
| FR-057 | T087, T088, T147 |
| FR-058 | T083, T086 |
| FR-059 | T083, T087 |
| FR-060 | T083, T086, T146 |
| FR-061 | T040, T124, T125 |
| FR-062 | T143 |
| FR-063 | T142 |
| FR-064 | T141 |
| FR-065 | T025, T073 |
| FR-066 | T130, T134 |
| FR-067 | T128 |
| FR-068 | T128 |
| FR-069 | T129, T139, T155 |
| SC-001 | T039, T141, T142 |
| SC-002 | T144 |
| SC-003 | T145 |
| SC-004 | T054 |
| SC-005 | T083 |
| SC-006 | T129, T153 |
| SC-007 | T080 |
| SC-008 | T092 |
| SC-009 | T157 |
| SC-010 | T112, T118 |
| SC-011 | T128 |
| SC-012 | T130 |
| SC-013 | T133 |
| SC-014 | T045, T138 |
| SC-015 | T055, T147 |

---

## Notes

- `[P]` marks tasks that touch different files and have no incomplete dependency.
- `[Story]` labels map tasks to spec user stories for traceability.
- `data-model.md` `Entity.field` citations are canonical; do not duplicate or contradict those constraints in implementation.
- Tests MUST run offline, without root, without NetworkManager or a real hotspot.
- Do not commit or push during task generation; commit only when implementation is explicitly requested.
- Stop at each checkpoint to validate the story independently.
- `/speckit.implement` reads `checklists/reliability.md` state as a gate but must not modify reviewer-owned markers.
- Phase 13 tasks carry explicit `FR-`/`SC-` references; `docs/traceability.md` (T154) is the authoritative requirement-to-task map for re-analysis.
- The CSV contract is authoritative for filtered-export semantics: `scope=period` rows are period-attributed and sum to the period totals; `scope=session` rows use whole-session values.

## Phase 14: Convergence

- [X] T165 Warn explicitly that non-hotspot traffic may be counted when the user designates a connection that is not a confirmed hotspot, per FR-012 (partial)
- [X] T166 Describe the measured host scope in the interface, stating that other devices sharing the hotspot are out of scope, per FR-017 (partial)
- [X] T167 Persist and restore the main window width/height preferences (validated at the 1024×600 minimum) per spec Key Entities Application Settings (missing)
- [X] T168 Validate an exported CSV in at least two common spreadsheet applications and record the result, per SC-007 (partial)
- [X] T169 Reconcile `contracts/csv-export.md` with the approved unit-configurable volume columns (`downloaded_gb`/`_mb`/`_kb`), per FR-033 (contradicts)
- [X] T170 Show link-quality context and cumulative cycle usage for each suspected drop in the History session details, matching the correlation view, per US8/AC6, FR-048 (partial)
