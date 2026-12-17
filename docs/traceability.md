# Requirement Traceability

Every functional requirement (`FR-001`–`FR-069`) and success criterion
(`SC-001`–`SC-015`) is mapped to at least one implementing or verifying task in
`specs/001-mobile-data-usage-monitor/tasks.md`. Phase 13 tasks carry explicit
requirement references; `tests/unit/test_traceability.py` fails when an in-scope ID
from `spec.md` is missing here.

| Requirement | Task IDs |
|---|---|
| FR-001 | T039, T040, T041 |
| FR-002 | T039, T040 |
| FR-003 | T039, T042 |
| FR-004 | T039, T043 |
| FR-005 | T039 |
| FR-006 | T039, T043 |
| FR-007 | T042, T152 |
| FR-008 | T031, T144 |
| FR-009 | T056, T058, T059 |
| FR-010 | T038, T059, T156 |
| FR-011 | T058, T059, T151 |
| FR-012 | T059, T152 |
| FR-013 | T054, T060, T063 |
| FR-014 | T055, T060, T147 |
| FR-015 | T061 |
| FR-016 | T062 |
| FR-017 | T063 |
| FR-018 | T037, T089, T148 |
| FR-019 | T033, T086, T146, T150 |
| FR-020 | T046, T047, T139, T145 |
| FR-021 | T048 |
| FR-022 | T045, T049, T140 |
| FR-023 | T044, T138 |
| FR-024 | T130 |
| FR-025 | T066, T070 |
| FR-026 | T069, T070 |
| FR-027 | T066, T068 |
| FR-028 | T066, T068, T153 |
| FR-029 | T066, T072 |
| FR-030 | T071 |
| FR-031 | T076, T077 |
| FR-032 | T074, T075, T077 |
| FR-033 | T074, T076 |
| FR-034 | T078 |
| FR-035 | T075, T076 |
| FR-036 | T094, T097, T099 |
| FR-037 | T094, T097 |
| FR-038 | T095, T096 |
| FR-039 | T091, T092, T095 |
| FR-040 | T092, T098, T099 |
| FR-041 | T093, T096, T130 |
| FR-042 | T092, T156 |
| FR-043 | T100, T104 |
| FR-044 | T100, T104 |
| FR-045 | T110, T149 |
| FR-046 | T101, T105 |
| FR-047 | T101, T157 |
| FR-048 | T102, T106, T158 |
| FR-049 | T102, T105, T157 |
| FR-050 | T116, T119 |
| FR-051 | T113, T116 |
| FR-052 | T117 |
| FR-053 | T118 |
| FR-054 | T112, T115, T118 |
| FR-055 | T113, T118 |
| FR-056 | T085 |
| FR-057 | T087, T088, T147 |
| FR-058 | T083, T086 |
| FR-059 | T083, T087 |
| FR-060 | T083, T086, T146 |
| FR-061 | T040, T124, T125 |
| FR-062 | T143 |
| FR-063 | T142 |
| FR-064 | T141 |
| FR-065 | T025, T073 |
| FR-066 | T130, T134 |
| FR-067 | T128 |
| FR-068 | T128 |
| FR-069 | T129, T139, T155 |
| SC-001 | T039, T141, T142 |
| SC-002 | T144 |
| SC-003 | T145 |
| SC-004 | T054 |
| SC-005 | T083 |
| SC-006 | T129, T153 |
| SC-007 | T080 |
| SC-008 | T092 |
| SC-009 | T157 |
| SC-010 | T112, T118 |
| SC-011 | T128 |
| SC-012 | T130 |
| SC-013 | T133 |
| SC-014 | T045, T138 |
| SC-015 | T055, T147 |

## Notes

- Task IDs are defined in `specs/001-mobile-data-usage-monitor/tasks.md`; `[X]` there
  records implementation status.
- Verification is automated wherever a deterministic offline test exists;
  environment-dependent checks are recorded in `docs/validation-results.md`.
