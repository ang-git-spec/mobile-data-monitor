"""Terminology gate: drops are always "suspected", never confirmed FUP (T158)."""

from __future__ import annotations

import re
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
FILES = (
    PROJECT_ROOT / "src/mobile_data_monitor/domain/baseline.py",
    PROJECT_ROOT / "src/mobile_data_monitor/services/notification_service.py",
    PROJECT_ROOT / "src/mobile_data_monitor/ui/dashboard_view.py",
    PROJECT_ROOT
    / "specs/001-mobile-data-usage-monitor/contracts/notifications.md",
)
FORBIDDEN = (
    # Negated statements such as "not a confirmed FUP event" are allowed.
    re.compile(r"(?<!not a )(?<!never )confirmed\s+(fup|throttl)", re.IGNORECASE),
    re.compile(r"(fup|throttl\w*)\s+confirmed", re.IGNORECASE),
    re.compile(r"speed\s+drop\s+confirmed", re.IGNORECASE),
    re.compile(r"carrier\s+throttl\w*\s+detected", re.IGNORECASE),
)


def test_drop_terminology_is_suspected_everywhere() -> None:
    combined = ""
    for path in FILES:
        text = path.read_text(encoding="utf-8")
        combined += text
        for pattern in FORBIDDEN:
            assert pattern.search(text) is None, f"{path} contains {pattern.pattern!r}"

    assert "Suspected speed drop" in combined
    assert "suspected" in combined.lower()
    baseline_source = FILES[0].read_text(encoding="utf-8")
    assert "suspected drop" in baseline_source
    notification_source = FILES[1].read_text(encoding="utf-8")
    assert 'notification_id = f"drop-{event.id}"' in notification_source
    dashboard_source = FILES[2].read_text(encoding="utf-8")
    assert "not a confirmed FUP event" in dashboard_source
    contract = FILES[3].read_text(encoding="utf-8")
    contract_flat = " ".join(contract.lower().split())
    assert "never claim a confirmed carrier action" in contract_flat
