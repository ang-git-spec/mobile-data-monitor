"""US6 UI test: the Resume-or-Finalize recovery prompt."""

from __future__ import annotations

import pytest

from fakes import make_connection, make_session

from mobile_data_monitor.domain.models import SessionCheckpoint

pytestmark = pytest.mark.xvfb


def _candidate():
    from mobile_data_monitor.services.recovery_service import RecoveryCandidate

    session = make_session(
        id=11,
        state="interrupted",
        ended_at_utc=None,
        started_at_utc="2026-12-14T16:00:00Z",
        duration_seconds=90,
        rx_bytes=1_000_000_000,
        tx_bytes=250_000_000,
    )
    checkpoint = SessionCheckpoint(
        session_id=11,
        checked_at_utc="2026-12-14T16:01:30Z",
        duration_seconds=90,
        rx_bytes=1_000_000_000,
        tx_bytes=250_000_000,
    )
    return RecoveryCandidate(
        session=session,
        connection=make_connection(),
        checkpoint=checkpoint,
        anchor_at_utc=checkpoint.checked_at_utc,
        detected_at_utc="2026-12-14T16:06:30Z",
    )


def test_recovery_dialog_shows_checkpoint_values_and_resumes(gtk) -> None:
    from mobile_data_monitor.ui.recovery_dialog import RecoveryDialog

    calls: list[str] = []
    dialog = RecoveryDialog(
        None,
        _candidate(),
        on_resume=lambda: calls.append("resume"),
        on_finalize=lambda: calls.append("finalize"),
    )
    assert dialog.resume_button.get_label() == "Resume session"
    assert dialog.finalize_button.get_label() == "Finalize at checkpoint"

    dialog.choose_resume()
    assert dialog.choice == "resume"
    assert calls == ["resume"]

    # A second choice is ignored once the dialog resolved.
    dialog.choose_finalize()
    assert dialog.choice == "resume"
    assert calls == ["resume"]


def test_recovery_dialog_can_finalize(gtk) -> None:
    from mobile_data_monitor.ui.recovery_dialog import RecoveryDialog

    calls: list[str] = []
    dialog = RecoveryDialog(
        None,
        _candidate(),
        on_resume=lambda: calls.append("resume"),
        on_finalize=lambda: calls.append("finalize"),
    )
    dialog.choose_finalize()
    assert dialog.choice == "finalize"
    assert calls == ["finalize"]


def test_main_window_presents_the_recovery_dialog(gtk) -> None:
    from gi.repository import Gtk

    from mobile_data_monitor.ui.dashboard_view import DashboardView
    from mobile_data_monitor.ui.main_window import MainWindow

    application = Gtk.Application(
        application_id="io.github.mobiledatamonitor.RecoveryTest"
    )
    window = MainWindow(
        application,
        DashboardView(),
        on_start=lambda: None,
        on_stop=lambda: None,
    )
    calls: list[str] = []
    dialog = window.present_recovery(
        _candidate(),
        lambda: calls.append("resume"),
        lambda: calls.append("finalize"),
    )
    assert window.recovery_dialog is dialog
    dialog.choose_resume()
    assert calls == ["resume"]
