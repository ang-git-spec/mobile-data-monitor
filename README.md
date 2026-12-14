# Mobile Data Monitor

A native, unprivileged Ubuntu desktop application that measures the host's data usage over a
user-designated phone Wi-Fi hotspot. It shows live download/upload totals and speeds, records
sessions in a local SQLite database, and never sends data off the machine.

The application is built with Python 3, GTK 4 through PyGObject, the NetworkManager D-Bus API,
Linux sysfs traffic counters, and the standard-library `sqlite3` module. There is no browser,
web server, daemon, container, root requirement, telemetry, or third-party runtime package.

## Governing documents

- [Project constitution](.specify/memory/constitution.md)
- [Feature specification](specs/001-mobile-data-usage-monitor/spec.md)
- [Implementation plan](specs/001-mobile-data-usage-monitor/plan.md)
- [Validation guide](specs/001-mobile-data-usage-monitor/quickstart.md)

## System prerequisites

Ubuntu 22.04 or 24.04 LTS desktop with:

```bash
sudo apt install python3 python3-gi gir1.2-gtk-4.0 libglib2.0-0 \
  network-manager libsqlite3-0
```

The application runs as the normal desktop user. Do not run it with `sudo`.

## Run from source

```bash
PYTHONPATH=src python3 -m mobile_data_monitor
```

## Development environment and offline tests

```bash
python3 -m venv --system-site-packages .venv
. .venv/bin/activate
python3 -m pip install -e '.[dev]'
pytest -q
```

`--system-site-packages` lets the virtual environment use the system GTK 4 and PyGObject
bindings. Tests are offline and deterministic; they use fake NetworkManager, sysfs, clock, and
notification adapters. Optional GTK tests can run under `xvfb-run` when a display is available.

## Data location

Session history lives only in:

```text
$XDG_DATA_HOME/mobile-data-monitor/mobile-data-monitor.sqlite3
```

The fallback is `~/.local/share/mobile-data-monitor/`. The directory is created with mode
`0700` and the database file with mode `0600`.
