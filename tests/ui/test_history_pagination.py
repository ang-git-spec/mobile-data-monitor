"""History pagination with 10,000 sessions: bounded queries and bounded RSS (T139).

The RSS budget is measured in a dedicated child process that imports only the
History view, because the pytest process also holds every other test module and
its allocations. That keeps the 200 MB application budget strict while a second
bound (growth from the first page to all 10,000 rows) protects against unbounded
per-row retention.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

from fakes import make_connection, seed_session_history

pytestmark = pytest.mark.xvfb
PAGE_SIZE = 50
PROJECT_ROOT = Path(__file__).resolve().parents[2]
MAX_RSS_MB = 200.0
MAX_GROWTH_MB = 50.0

RSS_HARNESS = """
from pathlib import Path


def rss_mb():
    for line in Path('/proc/self/status').read_text().splitlines():
        if line.startswith('VmRSS:'):
            return int(line.split()[1]) / 1024
    raise SystemExit('VmRSS missing')


import gi
gi.require_version('Gtk', '4.0')
from gi.repository import Gtk
Gtk.init()

from fakes import make_connection, seed_session_history
from mobile_data_monitor.services.repository import initialize_database
from mobile_data_monitor.ui.history_view import HistoryView

repository = initialize_database(':memory:')
connection = repository.insert_connection(make_connection(id=None))
seed_session_history(repository, 10_000, connection.id)
view = HistoryView(repository)
baseline = rss_mb()
while view.model.loaded_items < view.model.total_items:
    view.model.load_more()
final = rss_mb()
growth = final - baseline
print(f'pagination RSS: baseline={baseline:.2f}MB final={final:.2f}MB growth={growth:.2f}MB')
if final > 200.0:
    raise SystemExit(f'RSS {final:.2f} MB exceeds 200 MB')
if growth > 50.0:
    raise SystemExit(f'RSS growth {growth:.2f} MB exceeds 50 MB for 10,000 rows')
"""


def test_history_pages_to_the_oldest_session_with_bounded_queries(
    repository, gtk, monkeypatch
) -> None:
    from mobile_data_monitor.ui.history_view import HistoryView

    connection = repository.insert_connection(make_connection(id=None))
    ids = seed_session_history(repository, count=10_000, connection_id=connection.id)

    limits: list[int] = []
    original = repository.list_session_summaries_filtered

    def recording(limit: int = 50, offset: int = 0, **filters):
        limits.append(limit)
        return original(limit=limit, offset=offset, **filters)

    monkeypatch.setattr(repository, "list_session_summaries_filtered", recording)

    view = HistoryView(repository)
    assert view.model.total_items == 10_000
    assert view.model.loaded_items == PAGE_SIZE
    assert limits == [PAGE_SIZE]
    assert view.more_button.get_visible() is True

    pages = 0
    while view.model.loaded_items < view.model.total_items:
        assert view.model.load_more() == PAGE_SIZE or (
            view.model.total_items - view.model.loaded_items < PAGE_SIZE
        )
        pages += 1
        assert pages <= 200

    assert view.model.loaded_items == 10_000
    assert set(limits) == {PAGE_SIZE}
    assert len(limits) == 200

    oldest = view.model.get_item(9_999)
    assert oldest.summary_id == ids[0]
    newest = view.model.get_item(0)
    assert newest.summary_id == ids[-1]


def test_pagination_rss_stays_bounded_in_a_dedicated_process(gtk) -> None:
    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join(
        [str(PROJECT_ROOT / "src"), str(PROJECT_ROOT / "tests" / "fixtures")]
    )
    env.setdefault("GTK_A11Y", "none")
    env.setdefault("GSK_RENDERER", "cairo")
    result = subprocess.run(
        [sys.executable, "-c", RSS_HARNESS],
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "pagination RSS:" in result.stdout
