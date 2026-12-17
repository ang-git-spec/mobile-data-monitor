"""History load performance: 10,000 sessions, first page under two seconds (T145)."""

from __future__ import annotations

import time

from fakes import make_connection, seed_session_history

from mobile_data_monitor.services.repository import initialize_database


def test_complete_count_and_first_page_render_within_two_seconds(
    tmp_database_path,
) -> None:
    repository = initialize_database(tmp_database_path)
    try:
        connection = repository.insert_connection(make_connection(id=None))
        ids = seed_session_history(repository, count=10_000, connection_id=connection.id)

        started = time.perf_counter()
        total = repository.count_sessions()
        first_page = repository.list_session_summaries(limit=50)
        elapsed = time.perf_counter() - started
        assert total == 10_000
        assert len(first_page) == 50
        assert first_page[0].id == ids[-1]
        assert elapsed < 2.0, f"history load took {elapsed:.3f}s"
    finally:
        repository.close()

    reopened = initialize_database(tmp_database_path)
    try:
        assert reopened.count_sessions() == 10_000
        assert reopened.list_session_summaries(limit=50)[0].id == ids[-1]
        assert reopened.list_session_summaries(limit=50, offset=9_950)[-1].id == ids[0]
    finally:
        reopened.close()
