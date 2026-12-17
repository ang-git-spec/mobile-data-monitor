"""Traceability gate: every in-scope requirement is mapped to task IDs (T154)."""

from __future__ import annotations

import re
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
SPEC = PROJECT_ROOT / "specs" / "001-mobile-data-usage-monitor" / "spec.md"
MATRIX = PROJECT_ROOT / "docs" / "traceability.md"
TASKS = PROJECT_ROOT / "specs" / "001-mobile-data-usage-monitor" / "tasks.md"

REQUIREMENT_RE = re.compile(r"\b(FR-\d{3}|SC-\d{3})\b")
TASK_RE = re.compile(r"\bT\d{3}\b")


def _ids(text: str) -> set[str]:
    return set(REQUIREMENT_RE.findall(text))


def test_every_spec_requirement_appears_in_the_traceability_matrix() -> None:
    spec_ids = _ids(SPEC.read_text(encoding="utf-8"))
    matrix_ids = _ids(MATRIX.read_text(encoding="utf-8"))
    assert len(spec_ids) == 69 + 15
    assert sorted(spec_ids - matrix_ids) == []
    assert sorted(matrix_ids - spec_ids) == []


def test_every_matrix_row_maps_to_at_least_one_task() -> None:
    rows = re.findall(
        r"^\| (FR-\d{3}|SC-\d{3}) \| (.+?) \|$",
        MATRIX.read_text(encoding="utf-8"),
        re.M,
    )
    assert len(rows) == 84
    task_ids = set(TASK_RE.findall(TASKS.read_text(encoding="utf-8")))
    for requirement, mapped in rows:
        found = TASK_RE.findall(mapped)
        assert found, f"{requirement} has no task IDs"
        assert set(found) <= task_ids, (
            f"{requirement} references unknown tasks {sorted(set(found) - task_ids)}"
        )
