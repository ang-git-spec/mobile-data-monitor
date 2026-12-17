# Packaging, Removal, and Purge

## Installing

The Debian packaging scaffolding lives in `packaging/debian/`. When `debhelper` is available:

```bash
dpkg-buildpackage -us -uc -b
sudo apt install ../mobile-data-monitor_0.1.0-1_all.deb
mobile-data-monitor
```

Without `dpkg-buildpackage` tooling, run from source:

```bash
PYTHONPATH=src python3 -m mobile_data_monitor
```

## Package contents

| Path | Owner |
|------|-------|
| `/usr/bin/mobile-data-monitor` | launcher (`python3 -m mobile_data_monitor`) |
| `/usr/lib/python3/dist-packages/mobile_data_monitor/` | application modules |
| `/usr/share/applications/io.github.mobiledatamonitor.MobileDataMonitor.desktop` | desktop entry |
| `/usr/share/icons/hicolor/scalable/apps/io.github.mobiledatamonitor.MobileDataMonitor.svg` | icon |

## Remove (uninstall)

```bash
sudo apt remove mobile-data-monitor
```

`postrm` deletes only package-owned program, desktop, icon, and bytecode-cache paths. It never
deletes user data. The local history remains in:

```text
$XDG_DATA_HOME/mobile-data-monitor/mobile-data-monitor.sqlite3
# fallback: ~/.local/share/mobile-data-monitor/mobile-data-monitor.sqlite3
```

## Purge

```bash
sudo apt purge mobile-data-monitor
```

Purging removes package configuration and prints where the user data was preserved. It does
**not** delete `$XDG_DATA_HOME/mobile-data-monitor/`: package scripts run as root and must not
guess or remove a user's local history.

## Deleting user data

Choose one:

1. In the app: **Detection settings → Delete all local data** (requires a second explicit
   click). This clears every application table in the SQLite database but leaves the file and
   schema in place, and touches nothing outside the data directory.
2. Manually remove the directory:

   ```bash
   rm -rf "${XDG_DATA_HOME:-$HOME/.local/share}/mobile-data-monitor"
   ```

Deleting individual sessions remains available in History with a confirmation dialog.

## Verification

`tests/integration/test_packaging_uninstall.py` asserts that `postrm` only removes
package-owned paths and preserves the XDG data directory, and
`tests/integration/test_delete_all_data.py` asserts that the in-app wipe clears every
application table while leaving unrelated files untouched.
