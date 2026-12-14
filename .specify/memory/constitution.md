# Mobile Data Monitor Constitution

## Core Principles

### I. Native Ubuntu Desktop Application

Mobile Data Monitor MUST ship as a native desktop application for Ubuntu, launched and
used without a browser, web server, or remote backend. The application MUST run as a
standard unprivileged desktop process, integrate with the Ubuntu desktop environment
(application launcher entry, window management, system theme), and MUST NOT require a
daemon, container, or root privileges for normal operation. Platform-specific behavior
MUST target supported Ubuntu LTS releases, and any privileged or system-level access
MUST be optional, explicitly requested by the user, and documented.

Rationale: A native desktop experience keeps the tool responsive, installable, and
usable offline, and avoids the resource overhead and attack surface of embedded web
runtimes.

### II. Resource Efficiency First

Low RAM and CPU usage is a primary product requirement, not an afterthought. Every
feature MUST be evaluated against explicit, release-level budgets for steady-state
memory and CPU usage, and those budgets MUST be documented and enforced by automated
measurement. The application MUST avoid busy-wait loops, unbounded caches, and
unbounded in-memory history; background work MUST be event-driven or use a documented,
configurable sampling interval. No feature may be merged if it exceeds the agreed
budget without an approved amendment that records the trade-off.

Rationale: The application is expected to run continuously on ordinary desktop
hardware; wasting resources would undermine its purpose of monitoring resource
consumption.

### III. Modular, Maintainable, Documented Code

The codebase MUST be organized into cohesive, loosely coupled modules with explicit
responsibilities and stable interfaces between them. Business logic MUST be separated
from UI and platform integration so that core behavior is independently testable.
Every public module, non-trivial function, data schema, and configuration option MUST
be documented at the point of definition and in the project documentation. Code MUST
follow the project's agreed style and lint rules, and MUST NOT be duplicated when a
shared abstraction is reasonable.

Rationale: Modularity and documentation keep the project understandable and safe to
change as measurement sources and UI requirements evolve.

### IV. Privacy by Design: Data Stays Local

All collected data MUST remain on the user's machine. Traffic measurements, usage
history, device identifiers, and configuration MUST be stored only in local
application data locations owned by the user, and MUST NOT be transmitted off-device
for any purpose. The application MUST NOT require an account, cloud sync, or remote
authentication. Logs and exports MUST be local, MUST avoid recording content or
payload data, and MUST be removable by the user. Any future feature that would move
data off-device requires a constitutional amendment before implementation.

Rationale: Traffic metadata can reveal sensitive behavior; local-only storage is the
strongest guarantee the project can offer and is a core user promise.

### V. No External Services or Telemetry

The application MUST NOT include analytics, crash reporting, usage tracking, update
pings, advertising, or any other telemetry, whether enabled by default or opt-in.
Runtime dependencies on external services, remote APIs, and hosted infrastructure are
prohibited. The application MUST function fully offline after installation. Network
access, if ever required for a narrowly scoped and approved feature, MUST be explicit,
user-initiated, documented, and disabled by default; the default build MUST contain no
telemetry or background network client.

Rationale: Eliminating telemetry and external services guarantees predictable
behavior, removes third-party data exposure, and keeps the application trustworthy
and auditable.

### VI. Reliable Traffic Measurements

Traffic measurements MUST be derived from a documented, verifiable source and MUST
state their units, sampling interval, and scope. The measurement pipeline MUST handle
counter resets, interface changes, device disconnects, clock adjustments, and
application restarts without producing silently corrupted totals. Gaps in data MUST be
detected and surfaced to the user rather than interpolated as real usage. Aggregation
rules MUST be deterministic and covered by tests using representative fixtures.
Reported totals MUST be reproducible from stored raw samples.

Rationale: The application's value depends entirely on users trusting its numbers;
unreliable or opaque measurements are worse than no measurement.

### VII. Durable SQLite Persistence

Persistent state MUST be stored in a local SQLite database. Schema changes MUST be
applied through versioned, forward-only migrations that are transactional and
idempotent. Writes MUST be transactional, and the application MUST recover cleanly
from crashes or power loss without data loss beyond the last uncommitted sample.
Queries used for reporting MUST be indexed and bounded so that history size does not
degrade responsiveness. The database file MUST live in the user's local application
data directory and MUST be backed up or exported only through explicit user action.

Rationale: SQLite provides a dependable, dependency-light local store; disciplined
migration and transaction rules keep long-running history intact.

### VIII. Automated Tests for Critical Components

Critical components MUST have automated tests that run offline and deterministically.
At minimum this includes measurement parsing and aggregation, counter-reset and gap
handling, SQLite schema migrations and persistence round-trips, and resource-budget
regressions. Tests MUST use fixtures rather than live network or device traffic, MUST
be runnable with a single documented command, and MUST pass before merge. Bug fixes
MUST include a regression test that fails without the fix.

Rationale: The measurement and persistence paths carry the project's core guarantees;
automated coverage is the only practical way to keep those guarantees from eroding.

### IX. Minimal Dependencies

The project MUST avoid unnecessary dependencies. Each runtime dependency MUST have a
documented justification, an actively maintained upstream, a license compatible with
the project, and no viable standard-library or existing-module alternative. New
dependencies MUST be proposed and reviewed before use, pinned to reproducible
versions, and audited for telemetry and background network behavior. Build and test
dependencies MUST remain separate from runtime dependencies, and unused dependencies
MUST be removed promptly.

Rationale: Fewer dependencies mean a smaller attack surface, lower memory and
maintenance cost, and fewer supply-chain risks, directly supporting the efficiency and
privacy principles.

## Technology & Platform Constraints

- **Platform**: Ubuntu LTS desktop is the only supported target for the initial
  release; other Linux distributions are best-effort and MUST NOT drive design
  decisions.
- **Runtime**: The implementation language and UI toolkit MUST be selected in the
  implementation plan and justified against Principles II, III, and IX. The chosen
  stack MUST produce a native desktop binary or package without requiring a bundled
  browser engine.
- **Storage**: SQLite is the only permitted persistent store; no external database
  server, cache service, or cloud storage may be introduced.
- **Packaging**: The application MUST be installable and upgradable through a
  documented local mechanism (for example a `.deb` package or a self-contained
  archive) and MUST uninstall cleanly while preserving user data only on explicit
  request.
- **Offline operation**: All features MUST work with no network connectivity, except
  for explicitly approved, user-initiated actions.
- **Data location**: All runtime data MUST reside under the user's local application
  data directory; nothing may be written outside it except standard desktop
  integration files created at install time.

## Development Workflow & Quality Gates

- **Plan gate**: Every `/speckit.plan` MUST include a Constitution Check that maps the
  design to all nine principles and records any justified deviation.
- **Task gate**: Every `/speckit.tasks` output MUST include tasks for documentation,
  automated tests, and resource-budget verification when the feature touches
  measurement, persistence, or background work.
- **Review gate**: Changes MUST be reviewed against this constitution. A reviewer MUST
  reject changes that introduce telemetry, external services, off-device data flow,
  unapproved dependencies, or unmeasured resource regressions.
- **Testing gate**: The documented test command MUST pass locally before merge; tests
  MUST NOT require network access, credentials, or physical mobile devices.
- **Documentation gate**: User-facing behavior, configuration, data schema, and
  measurement semantics MUST be documented in the same change that introduces them.
- **Complexity justification**: Any added complexity, dependency, or resource cost
  MUST be justified in the plan or pull request, including the simpler alternative
  that was rejected and why.

## Governance

This constitution supersedes conflicting local conventions, templates, and ad hoc
practices. When guidance conflicts, the constitution prevails and the conflicting
material MUST be updated or retired.

**Amendment procedure**: Amendments MUST be proposed as a documented change to this
file, state the motivation and impact on existing features, update the Sync Impact
Report, and receive approval from the project maintainer before taking effect.
Amendments MUST NOT be bundled with feature implementation work.

**Versioning policy**: Constitution versions follow semantic versioning.
MAJOR increments for backward-incompatible governance changes such as removing or
redefining a principle; MINOR increments for adding a principle or materially
expanding guidance; PATCH increments for clarifications and non-semantic refinements.

**Compliance review**: Every specification, plan, task list, and pull request MUST be
checked against this constitution. Non-compliance MUST be recorded with a rationale
and either corrected or approved as an explicit, time-bounded exception. Resource
budgets and test results MUST be re-verified before each release.

**Version**: 1.0.0 | **Ratified**: 2026-12-14 | **Last Amended**: 2026-12-14
