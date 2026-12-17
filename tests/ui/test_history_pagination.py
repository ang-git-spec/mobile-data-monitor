"""History pagination with 10,000 sessions: bounded queries and bounded RSS (T139)."""

from __future__ import annotations

from pathlib import Path

import pytest

from fakes import make_connection, seed_session_history

pytestmark = pytest.mark.xvfb

PAGE_SIZE = 50


def _rss_mb() -> float:
    for line in Path("/proc/self/status").read_text(encoding="utf-8").splitlines():
        if line.startswith("VmRSS:"):
            return int(line.split()[1]) / 1024.0
    raise AssertionError("VmRSS missing")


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
    assert _rss_mb() <= 200.0
