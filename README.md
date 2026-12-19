# Mobile Data Monitor

A native, unprivileged Ubuntu desktop application that measures the host's data usage over a
user-designated phone Wi-Fi hotspot. It shows live download/upload totals and speeds, records
sessions in a local SQLite database, and never sends data off the machine.

The application is built with Python 3, GTK 4 through PyGObject, the NetworkManager D-Bus API,
Linux sysfs traffic counters, and the standard-library `sqlite3` module. There is no browser,
web server, daemon, container, root requirement, telemetry, or third-party runtime package.

## Screenshots / Tab Preview

| Dashboard | History |
|-----------|---------|
| ![Dashboard tab](docs/screenshots/dashboard.png) | ![History tab](docs/screenshots/history.png) |

| Alerts | Correlation |
|--------|-------------|
| ![Alerts tab](docs/screenshots/alerts.png) | ![Correlation tab](docs/screenshots/correlation.png) |

The images are rendered from the real GTK widgets with the application stylesheet by
`scripts/capture_screenshots.py` (run it with
`PYTHONPATH=src .venv/bin/python scripts/capture_screenshots.py` after changing the UI).

## Features

- **Live measurement**: downloaded GB, uploaded GB, total GB, download/upload Mbps, and session
  duration, refreshed once per second from the designated hotspot's counters only.
- **Hotspot designation**: explicit, persisted choice of the monitored connection; plausible
  hotspots are suggestions only and nothing starts automatically.
- **Isolation**: wired, VPN, bridge, loopback, and virtual interfaces are excluded; if the
  hotspot disappears, counting pauses and never follows another connection.
- **History**: reverse-chronological sessions with a complete detail panel, paged queries, and
  confirmed deletion.
- **Statistics**: day/week/month filters with local-time boundaries, Monday week starts,
  previous/next navigation, and empty states.
- **CSV export**: filtered or full-history export, UTF-8 with BOM, atomic replacement, and an
  explicit overwrite confirmation.
- **Usage alerts**: session/day/week/month thresholds with one local notification per rule per
  period and an in-app indicator for thresholds crossed while the app was closed.
- **Baseline and suspected drops**: a 10-minute median warm-up baseline per connection and
  direction, upward-only adaptation, and sustained-drop detection that is always labeled
  suspected, never a confirmed FUP event.
- **FUP correlation**: cumulative cycle usage, every suspected drop with its usage, and a
  min-max/median estimate only when at least three events exist.
- **Recovery**: an unfinished session is detected at startup and can be resumed or finalized at
  the last checkpoint, losing at most 30 seconds of usage.

## Architecture summary

The code is layered: a pure `domain` package (models, units, periods, measurement, baseline,
correlation, alert rules), a `services` package (SQLite repository and migrations, session,
recovery, alert, notification, export), and a GTK 4 `ui` package (dashboard, history,
correlation, alerts, recovery dialog, settings). Adapters isolate D-Bus, sysfs, SQLite,
notifications, and GTK so domain behavior is testable offline. See
[docs/architecture.md](docs/architecture.md).

## Non-root, offline, and privacy guarantees

- Runs entirely as the normal desktop user; no root, kernel module, packet capture, or router
  access is required or attempted.
- No telemetry, analytics, crash reporting, update checks, or external services. The only
  network activity is the host traffic being measured through kernel counters.
- All stored data stays in the XDG data directory; nothing is uploaded or shared.
- Notifications are local desktop notifications only.

## System prerequisites

Ubuntu 22.04 or 24.04 LTS desktop with:

```bash
sudo apt install python3 python3-gi gir1.2-gtk-4.0 libglib2.0-0 \
  network-manager libsqlite3-0
```

The application runs as the normal desktop user. Do not run it with `sudo`.

## Install and run on Ubuntu

### 1. System packages

Ubuntu 22.04 or 24.04 LTS:

```bash
sudo apt update
sudo apt install python3 python3-gi gir1.2-gtk-4.0 libglib2.0-0 \
  network-manager libsqlite3-0
```

Run as your normal desktop user. Never use `sudo` for the app itself.

### 2. Virtual environment

```bash
cd /path/to/project-mobile-data-monitor
python3 -m venv --system-site-packages .venv
. .venv/bin/activate
```

`--system-site-packages` lets the environment use the system GTK 4 and PyGObject
bindings; no runtime package is downloaded into the environment.

### 3. Run with persistent data

```bash
export XDG_DATA_HOME="$HOME/.local/share"   # persistent; do NOT point this at /tmp
PYTHONPATH=src python3 -m mobile_data_monitor
```

The database is stored in `$XDG_DATA_HOME/mobile-data-monitor/`. Directories under `/tmp`
are cleared on reboot or logout, so a `/tmp` data home would silently lose history; use a
persistent location.

### Packaging

A `.deb` package is planned for a future release. Developer scaffolding already exists in
`packaging/debian/` (see [docs/package.md](docs/package.md)) and can be built with
`dpkg-buildpackage -us -uc -b` once `debhelper` is installed; until then use the
run-from-source command above.

**Packaging blocker in this environment**: `dpkg-buildpackage` and `dpkg-deb` are present, but
the `debhelper` package (`dh`) is not installed, so `dpkg-buildpackage` cannot run the
`packaging/debian/rules` build. The packaging scaffolding is inspected by
`tests/integration/test_packaging_uninstall.py`.

## Using the application

1. Connect the phone hotspot and open the Dashboard.
2. Pick the hotspot in the connection selector and click **Designate as hotspot**. Only that
   interface is counted; suggestions are never selected automatically.
3. Press **Start** to begin a session and **Stop** when finished. Totals, speeds, duration,
   baseline, and suspected-drop state update live.
4. Open **History** to filter by Day/Week/Month, connection, or a From/To date-time range, view
   a session's details, or export CSV.
5. Use **Alerts** to configure thresholds (period, metric, unit), **Detection settings** to
   recalibrate the baseline or configure the usage cycle, and **Correlation** to review
   suspected drops against cumulative cycle usage.

## Development environment and offline tests

```bash
python3 -m venv --system-site-packages .venv
. .venv/bin/activate
python3 -m pip install -e '.[dev]'
pytest -q                 # headless: UI tests skip without a display
xvfb-run -a pytest -q tests/ui
```

`--system-site-packages` lets the virtual environment use the system GTK 4 and PyGObject
bindings. Tests are offline and deterministic; they use fake NetworkManager, sysfs, clock, and
notification adapters. See [docs/testing.md](docs/testing.md).

## Continuous integration

`.github/workflows/ci.yml` runs the offline suite on `ubuntu-latest` for pushes to `main`
and for pull requests. It installs GTK 4/PyGObject, Xvfb, and D-Bus, creates a
`--system-site-packages` virtual environment, installs `pytest`, and runs:

```bash
xvfb-run -a dbus-run-session -- .venv/bin/python -m pytest -q
```

Hardware-dependent checks (real NetworkManager, a phone hotspot, quickstart scenarios A–J)
are deliberately not part of CI.

## Resource budgets

The release budget is at most 200 MB resident memory and 2% average CPU while monitoring, and
at most 1% average CPU while idle with no active session. Real-process verification runs the
actual GTK process under `xvfb-run` and reads `/proc/<pid>/status` and `/proc/<pid>/stat`
(`tests/integration/test_resource_budget.py`). Measured sign-off is recorded in
[docs/validation-results.md](docs/validation-results.md).

## CSV schema summary

Both export modes share one header, in this order:

```text
scope, period_key, session_id, started_at_local, ended_at_local,
duration_hhmmss, duration_seconds, downloaded_gb, uploaded_gb, total_gb,
connection_name, connection_type, status, recovery_gap_seconds, suspected_drop_count
```

`scope` is `period` for filtered rows (with a `day:/week:/month:` `period_key`) and `session`
for full-history rows. Volume columns use the configured display unit (`GB` by default,
or `MB`/`KB`; the header suffix follows) and durations use `HH:MM:SS`; timestamps are local
ISO 8601 with an offset. Filtered rows use period-attributed values that sum to the displayed period totals;
full-history rows use whole-session values. The full schema, semantics, and failure handling
are in [docs/csv-export.md](docs/csv-export.md).

## Data location, removal, and purge

Session history lives only in:

```text
$XDG_DATA_HOME/mobile-data-monitor/mobile-data-monitor.sqlite3
```

The fallback is `~/.local/share/mobile-data-monitor/`. The directory is created with mode
`0700` and the database file with mode `0600`.

Removing the Debian package deletes only package-owned program, desktop, and icon files. It
never deletes user data. Purging the package also leaves the XDG data directory intact; delete
it manually, or use the app's "Delete all local data" action, if you want the history gone.
See [docs/package.md](docs/package.md).

## Troubleshooting

- **No connections listed**: confirm NetworkManager is running (`systemctl status
  NetworkManager`) and that the user can access its D-Bus API. The app never falls back to
  `nmcli` or root.
- **Counters unavailable**: verify the hotspot interface exists and is readable in
  `/sys/class/net/<interface>/statistics/`. Counting pauses rather than switching connections.
- **No desktop notifications**: install the app's `.desktop` entry (the Debian package does
  this) so the notification daemon can associate the notification; the app also shows an
  in-app fallback.
- **GTK tests skipped**: set a display or use `xvfb-run -a pytest -q tests/ui`.
- **Noisy PyGObject deprecation warning**: the GLib override warning comes from the system
  PyGObject package, not this application.

## License

Copyright (c) 2026 MikeDev
MIT. See `packaging/debian/copyright` for the full license text. The application is
provided as-is, without warranty.
