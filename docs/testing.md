# Testing

The suite is offline and deterministic. It never touches the real filesystem outside
pytest's temporary directories, D-Bus, sysfs counters, the network, or a notification
daemon. Run it with:

```bash
.venv/bin/python -m pytest -q
```

UI tests use the `gtk` fixture, which skips when no display is available and fails
instead when `MDM_REQUIRE_DISPLAY=1` is set so CI cannot silently skip them.

## Test strategy

| Layer | Location | What it proves |
|-------|----------|----------------|
| Unit | `tests/unit/` | Pure domain math: units, periods, measurement windows, alert rules, recovery-gap math, identity keys |
| Integration | `tests/integration/` | SQLite persistence and service orchestration with fakes: sessions, history, statistics, export, recovery, alerts, notifications |
| UI | `tests/ui/` | GTK widgets under a display: dashboard, history, connection selector, statistics/export, alerts editor, recovery dialog |

Fakes live in `tests/fixtures/fakes.py`: `FakeClock` (separate monotonic, boottime, and
wall sources), `FakeTrafficSource` (scriptable counters), `FakeNetworkManager`,
`FakeNotifier`, and the `make_connection`/`make_session` builders.

## Running offline tests

```bash
.venv/bin/python -m pytest -q                    # everything, UI skipped without a display
.venv/bin/python -m pytest -q tests/unit         # domain only
.venv/bin/python -m pytest -q tests/integration   # SQLite and services
xvfb-run -a .venv/bin/python -m pytest -q tests/ui
```

Runtime code depends only on the Python standard library and system packages (GTK,
PyGObject, NetworkManager D-Bus, SQLite). `pytest` is a development-only dependency.

## Fakes and deterministic clocks

`FakeClock` advances monotonic, boottime, and wall time together with `advance()`, can
move only wall time (`set_wall`) for clock-correction tests, and can advance boottime and
wall without monotonic time (`advance_suspend`) for suspend tests. `FakeTrafficSource`
returns scripted counter readings, per-interface counters, or scripted exceptions.
Statistics and export tests pin `ZoneInfo("America/New_York")` so local midnight and
Monday week starts are deterministic.

## SQLite migration and repository tests

`test_migrations.py` and `test_repository.py` open temporary databases, check schema
version handling, constraints, cascades, identity matching, and pagination. Repository
statistics tests verify that sample deltas are attributed by local period boundaries and
that recovery gaps are excluded from duration while connection/suspend gaps are not.

## Measurement and continuity tests

`test_measurement.py` and `test_counter_continuity.py` cover rolling windows, counter
resets, suspend discontinuities, and the tracker's `resume()` entry point, which restores
accumulated totals from a checkpoint and sets a fresh counter baseline.

## Recovery scenarios (US6)

| Scenario | Expected outcome | Test |
|----------|------------------|------|
| App starts with an `active` row | Row becomes `interrupted`; a prompt candidate exposes the checkpoint anchor | `test_recovery.py`, `test_recovery_service.py` |
| No unfinished session (clean stop) | `detect()` returns None; no prompt | `test_recovery_service.py` |
| Resume | Same session stays open, totals and duration continue from the checkpoint, a `recovery` gap is recorded and excluded from duration, counters re-baseline so downtime traffic is not attributed | `test_recovery_service.py`, `test_recovery_counters.py` |
| Finalize | Session ends at `session_checkpoints.checked_at_utc`, state is `recovered`, totals come from the checkpoint, the checkpoint row is deleted | `test_recovery_service.py` |
| Crash loss bound | Last checkpoint is at most one 30-second interval behind the crash, so at most 30 seconds of usage is lost | `test_recovery_service.py` |
| No double counting | Session bytes equal the sum of recorded sample deltas after resume and stop | `test_recovery_service.py` |
| Resume prompt UI | The dialog shows checkpoint values and invokes exactly one of Resume/Finalize | `test_recovery_dialog.py` |
| Counter reset / suspend gaps | Persisted as `counter_reset` and `suspend` kinds by the live service | `test_session_service.py`, `test_counter_continuity.py` |

The 30-second bound comes from the checkpoint cadence: `SESSION_CHECKPOINT_SECONDS` is
written transactionally at most every 30 seconds, and resume re-baselines counters so any
traffic during downtime is never attributed to the session.

## Alert scenarios (US7)

| Scenario | Expected outcome | Test |
|----------|------------------|------|
| Rule CRUD | Rules persist across repository reopen; edit and delete work | `test_alert_service.py`, `test_alerts_view.py` |
| Threshold crossing | One event and one notification per rule per period | `test_alert_service.py` |
| Continued usage | No second notification in the same period | `test_alert_service.py` |
| New period | A new period key fires again | `test_alert_service.py` |
| Disabled rule / no rules | Never notifies | `test_alert_service.py` |
| Evaluation cadence | At most once per 5 seconds unless forced | `test_alert_service.py` |
| App closed at crossing | Startup indicator only; no late notification and no event row | `test_alert_service.py`, `test_alerts_view.py` |
| Notification IDs | `alert-rule-<id>-<period_key>`, `drop-<id>`, `recovery-<session_id>`, `connection-lost-<session_id>`; once per event/outage/session | `test_notifications.py` |
| Suspected wording | Speed-drop notifications say "Suspected" and never claim a confirmed carrier action | `test_notifications.py` |
| Fallback | A missing or failing daemon uses the in-app banner and keeps the record | `test_notifications.py` |

## GTK display tests

UI tests build real widgets on the display (`DISPLAY`/`WAYLAND_DISPLAY`) and assert on
widget state rather than pixels. Without a display they are skipped unless
`MDM_REQUIRE_DISPLAY=1` is set.

## Resource and performance benchmarks

`test_export_performance.py` seeds twelve months of sessions and samples and asserts that
both full-history and filtered exports finish in under five seconds. The export streams
rows through a bounded iterator and writes to a same-directory temporary file.
