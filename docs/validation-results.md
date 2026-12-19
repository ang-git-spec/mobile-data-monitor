# Validation Results

## Environment

- Ubuntu LTS-family Linux on x86-64, GTK 4 through system PyGObject.
- Python 3.14 virtual environment created with `--system-site-packages`.
- A display is available (`DISPLAY`), so GTK tests run directly. `xvfb-run` is **not**
  installed in this environment, so UI tests run on the available display instead of a
  fresh Xvfb server.
- `dpkg-buildpackage` and `dpkg-deb` exist, but `debhelper` (`dh`) is not installed, so no
  `.deb` could be built here (T127). See the README for the exact blocker and the
  run-from-source fallback.

## Automated test runs (T132)

| Command | Result |
|---------|--------|
| `.venv/bin/python -m pytest -q` | **366 passed**, 37 warnings in 96.23 s |
| `.venv/bin/python -m pytest -q tests/ui` | **58 passed**, 37 warnings in 3.55 s |

No test requires root, NetworkManager, a real hotspot, or a physical phone. The warnings are
PyGObject/asyncio deprecations from the system packages.

## Real-process resource budget (T128, T135)

Measured through `/proc/<pid>/status` and `/proc/<pid>/stat` on the actual
`python -m mobile_data_monitor` GTK process in test-only demo mode (70 s synthetic
monitoring session + idle window):

| Metric | Measured | Budget | Result |
|--------|----------|--------|--------|
| Maximum RSS | **143.4 MB** | ≤ 200 MB | PASS |
| Average CPU while monitoring | **0.21 %** | ≤ 2 % | PASS |
| Average CPU while idle | **0.00 %** | ≤ 1 % | PASS |

## Performance (T129, T145, T155)

Seeded 12 months / 10,000 sessions with samples:

| Query | Measured | Target |
|-------|----------|--------|
| Day statistics | 0.5 ms | < 2 s |
| Week statistics | 1.2 ms | < 2 s |
| Month statistics | 4.1 ms | < 2 s |
| History first page (50 rows) | 0.3 ms | < 2 s |
| Full keyset iteration (10,000 rows) | 50.2 ms | bounded memory |
| Full-history CSV export (10,000 rows) | **112 ms** | < 5 s |

**Query worker decision (T155):** the export path initially measured 244 ms for 10,000
rows, above the 200 ms threshold. After replacing correlated per-row counts with grouped
joins and OFFSET pages with keyset pages, it measures 112 ms. No benchmark exceeds 200 ms,
so the short-lived read-only worker (`services/query_worker.py`) is **not shipped**. The
synchronous bounded-page design is retained and documented in `docs/architecture.md`.

## Quickstart scenarios A–J (T133) — BLOCKED

The end-to-end scenarios require a real Ubuntu desktop with NetworkManager, a phone Wi-Fi
hotspot, and physical kernel counters. This environment has none of the physical hardware,
so scenarios A–J were not executed here and are left unchecked. Their deterministic
portions are covered by automated tests:

- A/B: connection selector and designation tests.
- C: measurement accuracy and session-service tests.
- D: connection isolation and route-warning tests.
- E: statistics, period boundary, CSV export and UI tests.
- F: recovery unit/integration/UI tests.
- G: alert service, notifications, and alerts-view UI tests.
- H/I: baseline, drop detection, correlation, and settings UI tests.
- J: resource budget, offline/privacy, and storage-permission tests.

A human run on real hardware remains required for final acceptance.

## Privacy and privilege audit (T134)

See [privacy-audit.md](privacy-audit.md). No outbound network client, telemetry, privileged
operation, or packet capture exists in `src/`.

## Reliability checklist review (T136)

`specs/001-mobile-data-usage-monitor/checklists/reliability.md` has 55 unchecked,
reviewer-owned questions. The markers were **not** modified. Review against implementation
evidence found:

- **CHK013 (continuous active transfer ambiguity)**: resolved by requiring the whole
  60-second window to carry traffic (`_count_active_seconds`), covered by
  `test_no_false_positive_long_run.py`.
- **CHK020/CHK021 (database failure modes)**: addressed by `DatabaseOpenError`, confirmed
  fresh start that preserves the old file, and in-memory continuation on read-only storage
  (`test_database_failure_modes.py`).
- **CHK051 (requirement IDs resolve)**: addressed by `docs/traceability.md` and
  `test_traceability.py`.
- **CHK010/CHK033/CHK039 (measurable targets)**: now backed by measurements above.
- All other questions concern specification clarity or coverage that is satisfied by the
  spec text plus the automated suites; no requirement correction was needed.

## Remediation gate combination (T159)

```bash
.venv/bin/python -m pytest -q tests/unit/test_docstrings.py tests/unit/test_traceability.py \
  tests/ui/test_history_pagination.py tests/integration/test_measurement_accuracy.py \
  tests/integration/test_resource_budget.py tests/integration/test_period_boundary_samples.py \
  tests/integration/test_export_service.py
```

Result: **41 passed** in 90.92 s. No gate was skipped or weakened.

## Remaining gaps

| Task | Status | Reason |
|------|--------|--------|
| T127 | BLOCKED | `debhelper` (`dh`) is not installed; `dpkg-buildpackage` cannot run the rules. |
| T133 | BLOCKED | Requires real Ubuntu desktop hardware, NetworkManager, and a phone hotspot. |

Everything else in Phase 12–13 was implemented and verified in this environment.

## Phase 14 convergence evidence (T165–T170)

| Task | Source | Evidence |
|------|--------|----------|
| T165 | FR-012 | `ConnectionSelector.designation_warning_label` warns that non-hotspot traffic may be counted for any designation, and the no-designation start error repeats it. Covered by `tests/ui/test_connection_selector.py` and `test_connection_warning.py`. |
| T166 | FR-017 | Host-scope copy states that only this computer's own traffic on the designated interface is measured and that other devices sharing the hotspot are out of scope. Asserted in `tests/ui/test_connection_selector.py`; repeated in the README. |
| T167 | Application Settings | Window width/height are validated through `SettingsService` (minimum 1024×600), applied at startup, and saved on close/shutdown. Covered by `tests/ui/test_designation_and_units.py`. |
| T168 | SC-007 | **LibreOffice Calc and GNOME Numeric are not installed** in this environment, and no third-party parser (pandas/openpyxl) is available. The exported CSV (GB/MB/KB, quoted comma and non-ASCII names) was therefore validated with Python's standard `csv` reader in the Excel dialect plus `csv.Sniffer` dialect/header detection, BOM, field-count, numeric, formula-safety, and cross-unit checks in `tests/integration/test_csv_spreadsheet_compatibility.py`. A GUI spreadsheet check remains outstanding on a desktop that has one. |
| T169 | FR-033 | `contracts/csv-export.md` now documents `downloaded/uploaded/total` `_gb`/`_mb`/`_kb` headers, the configured-unit semantics (GB default), the `range:<from>_<to>` period key, and filter behavior. |
| T170 | US8/AC6, FR-048 | History drop details show timestamp, direction, observed vs baseline speed, signal (or "unavailable"), cycle usage in the active unit, and suspected status. Covered by `tests/ui/test_history_view.py`. |

Screenshots for the README were rendered from the real widgets with the application
stylesheet by `scripts/capture_screenshots.py` into `docs/screenshots/`.
