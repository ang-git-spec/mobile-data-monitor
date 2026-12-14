# Feature Specification: Mobile Data Monitor

**Feature Branch**: `main`

**Feature Directory**: `specs/001-mobile-data-usage-monitor/`

**Created**: 2026-12-14

**Status**: Draft

**Input**: User description: "Develop Mobile Data Monitor, a lightweight Ubuntu desktop application to monitor mobile data usage shared from a phone via Wi-Fi hotspot. The carrier has an unlimited plan with a Fair Usage Policy (FUP) that reduces or throttles speed after reaching a certain usage threshold; the limit is initially unknown. The application must allow: (1) manually starting and stopping usage counting, (2) displaying real-time download and upload, (3) displaying current download and upload speed in Mbps, (4) displaying downloaded GB, uploaded GB, and total usage, (5) displaying session duration, (6) automatically saving each session to a SQLite database, (7) viewing session history, (8) filtering statistics by day, week, and month, (9) exporting statistics to CSV, (10) configuring usage alerts, (11) recording baseline/typical speeds and detecting significant drops, (12) correlating potential speed reductions with cumulative usage, (13) recovering data from a session interrupted by a reboot, (14) accurately identifying the phone hotspot and excluding home fiber connections. Additional requirements: the interface must be modern, dark, minimal, and native to Ubuntu; knowing the FUP limit in advance must not be required; the application must work completely without Internet access except for the connection being monitored; comply with .specify/memory/constitution.md (v1.0.0)."

## Clarifications

### Session 2026-12-14

- Q: When both home Wi-Fi and the phone hotspot appear as Wi-Fi connections, how should the app decide which one is the mobile hotspot? → A: The app suggests plausible hotspot connections but never auto-selects one; the user must explicitly designate the hotspot before counting starts.
- Q: When the designated hotspot disconnects and later reconnects during an active session, what should the app do? → A: Pause counting on disconnect; auto-resume only if the same hotspot identity returns, otherwise remain paused and require explicit user confirmation.
- Q: When an interrupted session is resumed after a reboot or unexpected exit, how should the time the app was not running affect the resumed session? → A: Record the recovery gap, exclude it from monitored duration and usage attribution, continue the same session with its prior totals, and show the gap in session details.
- Q: How should current speed be calculated so it is stable enough to trust and compare against a baseline for throttling detection? → A: Use a short rolling average (about 3 seconds) for live display and a longer rolling average (about 60 seconds) for baseline and drop evaluation, excluding idle samples.
- Q: What should the app require before recording a speed drop as a possible FUP throttling event? → A: Record a drop only during continuous active transfer on the same connection, attach link-quality/signal context when available, and label the event as suspected throttling rather than confirmed FUP.
- Q: Should a filtered CSV export contain whole sessions or only usage inside the selected period? → A: Filtered exports use period-attributed per-session values so that summing the exported rows equals the selected period's totals; full-history exports use whole-session values, and a `scope` column distinguishes the two.
- Q: Which usage-cycle start days must be configurable? → A: Any day from 1 to 31; for months shorter than the configured day, the cycle boundary clamps to the last day of that month.
- Q: How does uninstalling the package affect local history? → A: Package removal deletes only package-owned program files, the desktop entry, and the icon; local history under `$XDG_DATA_HOME/mobile-data-monitor/` remains until the user explicitly uses the in-app "Delete all local data" action or removes that documented directory. `apt purge` MUST NOT delete user history silently.

## User Scenarios & Testing *(mandatory)*

### User Story 1 - Monitor a Live Data Session (Priority: P1)

A user turns on their phone's Wi-Fi hotspot, connects the Ubuntu laptop to it, and opens
Mobile Data Monitor. They press Start, watch download and upload totals and speeds update
in real time, check how long the session has been running, and press Stop when finished.

**Why this priority**: Live measurement and manual control are the core purpose of the
product. Without this journey, none of the history, alerting, or analysis features have
data to work with.

**Independent Test**: Launch the app on a machine connected to a designated hotspot,
start a session, generate a known amount of download and upload traffic, and verify that
displayed totals, speeds, and duration track the reference measurement and freeze on stop.

**Acceptance Scenarios**:

1. **Given** the app is idle and a hotspot connection is designated, **When** the user
   presses Start, **Then** the session enters a monitoring state and all live values begin
   at zero and update at least once per second.
2. **Given** an active session with ongoing transfer, **When** one minute of traffic
   passes, **Then** downloaded GB, uploaded GB, total GB, download/upload Mbps, and session
   duration reflect the observed traffic and elapsed time within the accuracy target.
3. **Given** an active session, **When** the user presses Stop, **Then** counting stops
   immediately, final values remain visible, and no further traffic is attributed to the
   session.
4. **Given** an active session, **When** the window is minimized or another application is
   in focus, **Then** monitoring and value updates continue.
5. **Given** an active session with no traffic, **When** time passes, **Then** duration
   continues to advance while speeds show zero without negative or erratic totals.

---

### User Story 2 - Review Saved Session History (Priority: P2)

Every completed session is saved automatically. The user opens History to see past
sessions, inspect a session's totals, duration, timestamps, and monitored connection, and
delete a session they no longer want.

**Why this priority**: Usage data is only useful if it survives app restarts and can be
reviewed later. Automatic persistence is required by the product and by the constitution.

**Independent Test**: Complete several sessions, restart the app, and verify that each
session appears once in reverse chronological order with correct values and can be opened
and deleted.

**Acceptance Scenarios**:

1. **Given** a session is stopped, **When** it completes, **Then** it is saved automatically
   without an explicit save action and appears at the top of the history list.
2. **Given** saved sessions, **When** the app is closed and reopened, **Then** all completed
   sessions are still present with unchanged values.
3. **Given** the history list, **When** the user opens a session, **Then** its start and end
   time, duration, downloaded GB, uploaded GB, total GB, monitored connection, and
   interruption status are shown.
4. **Given** a saved session, **When** the user deletes it and confirms, **Then** it is
   removed from history and from all statistics.
5. **Given** an active session, **When** the app is closed normally, **Then** the user is
   warned that monitoring will stop and the session is saved before exit.

---

### User Story 3 - Measure Only the Phone Hotspot (Priority: P3)

The user has both home fiber (Ethernet or home Wi-Fi) and the phone hotspot available. The app
may suggest which Wi-Fi networks look like phone hotspots, but it never chooses one on its
own. The user explicitly designates the phone hotspot as the monitored connection, and the app
counts only traffic that passes over that connection, never the fiber link.

**Why this priority**: Measuring the wrong link produces plausible but false usage data,
which undermines every downstream statistic and FUP conclusion.

**Independent Test**: With fiber and hotspot active simultaneously, designate the hotspot,
run traffic over both links, and confirm that only hotspot traffic is counted; disconnect the
hotspot and confirm the app does not fall back to fiber, then reconnect the same hotspot and
confirm counting resumes with unchanged totals.

**Acceptance Scenarios**:

1. **Given** both a wired home connection and a phone hotspot are active, **When** the user
   designates the hotspot, **Then** the app counts only traffic on the hotspot connection
   and excludes the wired connection.
2. **Given** a designated hotspot, **When** the app restarts, **Then** the designation is
   remembered and shown on the main screen.
3. **Given** an active session, **When** the designated hotspot disconnects, **Then**
   counting pauses, the user is notified, and the app does not switch to another connection
   automatically; **When** the same hotspot identity returns, **Then** counting resumes with
   unchanged totals.
4. **Given** no hotspot is designated or available, **When** the user tries to start
   monitoring, **Then** the app requires an explicit connection choice and warns that
   non-hotspot traffic may be counted.
5. **Given** a session in progress, **When** the user changes the monitored connection,
   **Then** the change requires explicit confirmation and is recorded in that session's
   details.
6. **Given** multiple Wi-Fi networks are visible, **When** the app lists them, **Then** it
   marks plausible hotspots as suggestions only and does not start monitoring until the user
   confirms a connection.

---

### User Story 4 - Filter Statistics by Day, Week, and Month (Priority: P4)

The user reviews usage for a specific day, week, or month, moves to previous periods, and
sees totals, session count, and total monitored time for the selected period.

**Why this priority**: FUP thresholds are evaluated over carrier billing periods, so the
user needs period-based totals to compare against observed throttling.

**Independent Test**: Create sessions across several days, weeks, and months, including a
session that crosses midnight, then select each period and verify the aggregates and
boundary attribution.

**Acceptance Scenarios**:

1. **Given** sessions on multiple days, **When** the user selects a day, **Then** only usage
   that occurred during that local calendar day is included.
2. **Given** a session spanning midnight, **When** daily statistics are calculated, **Then**
   usage is attributed to the day in which it occurred rather than wholly to the start day.
3. **Given** a selected week or month, **When** the view loads, **Then** downloaded GB,
   uploaded GB, total GB, session count, and total session duration are shown for that
   period.
4. **Given** a selected period, **When** the user moves to the previous or next period,
   **Then** the statistics update to that period.
5. **Given** a period with no sessions, **When** it is selected, **Then** the view shows zero
   usage and a clear empty state rather than an error.

---

### User Story 5 - Export Statistics to CSV (Priority: P5)

The user exports the currently filtered statistics or the full session history to a CSV
file and opens it in a spreadsheet for their own records.

**Why this priority**: Users need portable data for personal budgeting and for comparing
usage against carrier statements.

**Independent Test**: Export a filtered view and the full history, open both files in a
spreadsheet, and verify row counts, columns, units, and values match the app.

**Acceptance Scenarios**:

1. **Given** a filtered statistics view, **When** the user exports it, **Then** a CSV file is
   created whose rows and totals match the selected period.
2. **Given** full history, **When** the user exports it, **Then** every saved session appears
   exactly once with its timestamps, duration, totals, connection, and interruption status.
3. **Given** an export destination that already exists, **When** the user selects it,
   **Then** the app asks for confirmation before overwriting.
4. **Given** a successful or failed export, **When** the operation finishes, **Then** the app
   reports the file location or a clear error.
5. **Given** an export is running, **When** it completes, **Then** no session data has been
   modified and the app remains usable offline.

---

### User Story 6 - Recover an Interrupted Session (Priority: P6)

The app or the computer restarts unexpectedly during a session. On the next launch, the app
detects the unfinished session and lets the user either continue it or finalize it at the
last saved checkpoint.

**Why this priority**: Losing hours of usage data after a crash or reboot would make the
tool untrustworthy for long monitoring periods.

**Independent Test**: Start a session, simulate an abrupt termination, relaunch, and verify
that the recovery prompt appears, that resuming does not reset or duplicate totals, and that
finalizing preserves the last checkpoint.

**Acceptance Scenarios**:

1. **Given** the app terminated without a clean stop, **When** it starts again, **Then** it
   detects the unfinished session and presents recovery options.
2. **Given** the recovery prompt, **When** the user chooses to resume, **Then** the same
   session continues with its previous totals preserved and the recovery gap excluded from its
   duration.
3. **Given** the recovery prompt, **When** the user chooses to finalize, **Then** the session
   ends at its last checkpoint and is marked as recovered in history.
4. **Given** a recovered session, **When** statistics are calculated, **Then** no usage is
   counted twice, the recovery gap is shown, and the session is marked as recovered.
5. **Given** no unfinished session, **When** the app starts, **Then** no recovery prompt is
   shown.

---

### User Story 7 - Configure Usage Alerts (Priority: P7)

The user creates alert rules such as "notify me after 5 GB in a day" or "notify me after
50 GB this month" so they can slow down before a suspected FUP threshold.

**Why this priority**: Alerts help the user act before throttling, but they depend on
reliable live measurement and persistence.

**Independent Test**: Create rules for different periods, generate usage past a threshold,
verify a single local notification per rule per period, and confirm rules survive restart.

**Acceptance Scenarios**:

1. **Given** an enabled rule with a 5 GB daily threshold, **When** daily usage crosses
   5 GB, **Then** a local desktop notification is shown within 10 seconds.
2. **Given** a rule has already alerted in the current period, **When** usage continues to
   grow, **Then** the same rule does not notify again until the next period begins.
3. **Given** a disabled rule, **When** its threshold is crossed, **Then** no notification is
   shown.
4. **Given** configured rules, **When** the app restarts, **Then** the rules are preserved.
5. **Given** the app was closed when a threshold was crossed, **When** it starts and usage is
   already above the threshold, **Then** the app indicates the exceeded rule without
   repeating a notification for every launch.
6. **Given** no rules are configured, **When** usage grows, **Then** no alerts are shown.

---

### User Story 8 - Detect Significant Speed Drops (Priority: P8)

The app learns the user's typical hotspot speed and warns when the current speed falls
significantly below that baseline for a sustained period, recording the event.

**Why this priority**: A sustained drop is the main observable symptom of FUP throttling and
is the evidence needed for correlation.

**Independent Test**: Establish a baseline with stable traffic, then constrain the
connection to a fraction of that speed for the configured duration and verify one drop event
and notification; repeat with a brief dip and verify no event.

**Acceptance Scenarios**:

1. **Given** at least 10 minutes of active traffic, **When** the app has enough observations,
   **Then** it establishes and displays a typical download and upload speed baseline.
2. **Given** an established baseline, **When** the 60-second rolling average download
   speed during continuous active transfer stays at or below 50% of the baseline for at
   least 2 minutes, **Then** a suspected speed-drop event is recorded and the user is
   notified.
3. **Given** an established baseline, **When** speed dips below the threshold for less than
   2 minutes, **Then** no drop event is recorded.
4. **Given** no active transfer, **When** the connection is idle, **Then** idle periods are
   not treated as speed drops.
5. **Given** an ongoing drop, **When** it persists, **Then** the user is notified once rather
   than repeatedly, and a new event requires recovery followed by another sustained drop.
6. **Given** a drop event, **When** the user opens its details, **Then** the time, observed
   speed, baseline speed, link-quality context when available, cumulative usage in the
   current cycle, and suspected-throttling status are shown.
7. **Given** a baseline, **When** the user recalibrates it, **Then** detection uses the new
   baseline from that point forward.

---

### User Story 9 - Correlate Speed Drops with Cumulative Usage (Priority: P9)

The user reviews the usage level at which speed drops occurred and sees an estimated range
for the carrier's unknown FUP threshold, without ever having to enter the limit.

**Why this priority**: This is the analytical payoff of the app: discovering the approximate
threshold from observed behavior. It depends on measurement, persistence, and drop
detection.

**Independent Test**: Seed a history with several drop events at known cumulative usage
levels, set the cycle start, and verify that the correlation view reports the observed drop
points and a clearly labeled estimate.

**Acceptance Scenarios**:

1. **Given** a configured cycle start date, **When** the user views the correlation screen,
   **Then** cumulative usage since that date is displayed.
2. **Given** recorded suspected speed drops, **When** the correlation view loads, **Then**
   each drop is listed with its timestamp, observed speed, and cumulative usage at that
   moment.
3. **Given** at least three suspected drops clustered in a usage range, **When** the view
   loads, **Then** it presents an estimated threshold range, clearly labeled as an estimate
   derived from observations.
4. **Given** fewer than three suspected drops, **When** the view loads, **Then** it states
   that there is insufficient data and does not invent an estimate.
5. **Given** no FUP limit was entered anywhere, **When** correlation is shown, **Then** the
   feature still produces its observations and estimate.
6. **Given** the user changes the cycle start date or resets cycle usage, **When** the change
   is confirmed, **Then** correlation calculations use the new cycle boundaries without
   deleting historical sessions.

---

### Edge Cases

- The monitored connection disappears mid-session: counting pauses, the user is notified,
  the session remains open, and no other connection is measured; the same hotspot resuming
  continues the session automatically, while a different connection requires confirmation.
- The connection's byte counters reset or wrap: totals continue from the last valid value,
  never go negative, and the event is noted in the session details.
- The system clock changes or daylight-saving time shifts: duration follows elapsed
  monotonic time, while period attribution uses the local calendar and remains consistent.
- The computer sleeps and resumes: the gap is recorded, duration reflects wall-clock elapsed
  time, and usage during sleep is not fabricated.
- The app is closed during an active session: the user is warned, the session is saved, and
  reopening does not create a duplicate session.
- The app or computer crashes or reboots mid-session: recovery is offered on next launch, the
  recovery gap is excluded from duration and usage attribution, and at most 30 seconds of
  usage is lost.
- Multiple phone hotspots or Wi-Fi networks are visible: the user must explicitly choose
  which one is the monitored hotspot.
- A VPN or virtual network interface is present: it is not treated as the hotspot and its
  traffic is not counted unless the user explicitly designates it with a warning.
- Multiple connections are active at once: only the designated hotspot's counters are counted,
  the other connections are excluded, and the app shows that they are not part of the
  measurement.
- The system's default route changes to another connection mid-session: counting continues
  only on the designated hotspot, the app warns that other traffic is excluded, and the app
  never follows the default route.
- Wi-Fi signal degrades or local interference occurs during an apparent drop: the event is
  recorded as a suspected drop with link-quality context, but it is not treated as evidence of
  FUP throttling on its own.
- Link-quality information is unavailable on the platform: the suspected drop is still
  evaluated during active transfer and the missing context is shown as unavailable.
- Traffic is too low to judge speed: no drop event is recorded, and evaluation waits for
  continuous active transfer.
- The database file is missing, unreadable, or corrupt: the app reports the problem, avoids
  overwriting recoverable data, and offers a fresh start only after confirmation.
- Disk is full or the data location is read-only: monitoring continues in memory, the user
  is warned that saving is failing, and the failure is visible in the session.
- A session spans multiple days, weeks, or months: usage is attributed at period boundaries.
- A very long session (weeks) or a large history (years) is opened: the interface remains
  responsive and aggregates within the performance target.
- A CSV destination is not writable or the file is open elsewhere: export fails with a clear
  message and no partial file is left behind.
- An alert threshold is crossed while the app is not running: the next launch indicates the
  exceeded rule without flooding the user with repeated notifications.
- The baseline is stale because network conditions changed permanently: the user can
  recalibrate, and the app avoids treating a new normal as an endless drop.
- The user starts monitoring with no traffic at all: totals remain zero, the session is still
  saved, and duration is recorded.
- The user deletes the active session's connection designation while monitoring: the app
  requires stopping the session first or explicit confirmation.

## Requirements *(mandatory)*

### Functional Requirements

**Session Control and Live Metrics**

- **FR-001**: Users MUST be able to start a new monitoring session with a single explicit
  action, and only one session may be active at a time.
- **FR-002**: Users MUST be able to stop the active session; stopping MUST immediately end
  counting, finalize the session, and preserve all recorded data.
- **FR-003**: The main view MUST show live downloaded GB, uploaded GB, and total GB for the
  active session, using decimal gigabytes (1 GB = 1,000,000,000 bytes).
- **FR-004**: The main view MUST show current download and upload speed in megabits per
  second (Mbps, decimal), based on a short rolling average of about 3 seconds and refreshed at
  least once per second; idle periods MUST be shown as zero speed.
- **FR-005**: The main view MUST show session duration in hours, minutes, and seconds,
  accumulated from the start of monitoring and excluding any recorded recovery gap during
  which the app was not running; recorded gaps MUST be visible in the session details.
- **FR-006**: The main view MUST clearly show whether the app is idle, monitoring,
  recovering, or viewing a completed session.
- **FR-007**: Monitoring and live updates MUST continue while the window is minimized or in
  the background.
- **FR-008**: Measured totals MUST stay within ±2% of a reference measurement over a
  continuous 10-minute transfer, MUST never decrease during a session, and MUST handle
  counter resets without producing negative values.

**Connection Selection and Accuracy**

- **FR-009**: The app MUST list available network connections with a human-readable name and
  type, and MAY suggest which connections are plausible phone hotspots; every suggestion MUST
  be labeled as unconfirmed and MUST NOT start monitoring on its own.
- **FR-010**: Users MUST explicitly designate the phone hotspot as the monitored connection,
  and the designation MUST persist across restarts.
- **FR-011**: The app MUST NOT automatically select any connection as the monitored hotspot,
  including a Wi-Fi network that resembles a phone hotspot or a wired/fiber connection.
- **FR-012**: When no hotspot is designated, starting a session MUST require an explicit
  connection choice and MUST warn that non-hotspot traffic may be counted.
- **FR-013**: While a session is active, only traffic on the designated connection MUST be
  counted; traffic on all other connections MUST be excluded. Counters from multiple
  connections MUST NOT be summed, and traffic MUST NOT be reattributed when the system's
  default route changes. If another connection is active at the same time, the app MUST show
  that it is excluded from the measurement.
- **FR-014**: If the designated connection disappears during a session, counting MUST pause,
  the user MUST be notified, and the session MUST remain open. When the same hotspot identity
  returns, counting MUST resume automatically without resetting totals; if a different
  connection appears, the app MUST remain paused and require explicit confirmation. The app
  MUST NOT switch to another connection automatically, and each connection outage MUST be
  recorded with its start and end time.
- **FR-015**: Changing the monitored connection during a session MUST require explicit
  confirmation and MUST be recorded in that session's details.
- **FR-016**: The main view MUST always display which connection is currently being
  monitored.
- **FR-017**: The measured scope MUST be the Ubuntu host's own traffic over the designated
  connection; traffic generated by other devices using the same hotspot is out of scope and
  MUST be described as such in the interface.

**Persistence and History**

- **FR-018**: Every session MUST be saved automatically at start, at least every 30 seconds
  while active, and at stop, to a local SQLite database in the user's application data
  directory. The 1-second live tick is not persisted; each 30-second write is a recovery
  checkpoint, and 60-second usage samples are persisted separately for statistics and baseline
  evidence.
- **FR-019**: Each saved session MUST record start and end timestamps, accumulated duration,
  downloaded bytes, uploaded bytes, total bytes, monitored connection name and type, lifecycle
  status (active, interrupted, completed, or recovered), recorded recovery gaps, and any
  detected drop events.
- **FR-020**: Users MUST be able to view session history in reverse chronological order with
  a summary of each session.
- **FR-021**: Users MUST be able to open a session to see its full details.
- **FR-022**: Users MUST be able to delete a session after confirmation; deletion MUST remove
  it from history and from all statistics. Users MUST also be able to delete all local data in a
  single explicit, confirmed action that removes sessions, samples, gaps, checkpoints, baselines,
  drop events, cycles, and alert data without touching anything outside the application data
  directory.
- **FR-023**: Completed sessions MUST remain unchanged across restarts except when deleted by
  the user.
- **FR-024**: All stored data MUST remain local; the app MUST NOT transmit session data,
  usage statistics, or identifiers off the device.

**Statistics and Filtering**

- **FR-025**: Users MUST be able to view statistics filtered by day, week, and month, and
  MUST be able to navigate to previous and next periods.
- **FR-026**: Weeks MUST start on Monday and periods MUST use the user's local time zone.
- **FR-027**: Statistics for a period MUST include downloaded GB, uploaded GB, total GB,
  number of sessions, and total monitored duration.
- **FR-028**: Usage MUST be attributed to the period containing each recorded 60-second sample
  timestamp; sessions crossing period boundaries MUST therefore have usage attributed at sample
  boundaries rather than assigned wholly to one period. Boundary accuracy is bounded by the
  60-second sample interval.
- **FR-029**: Statistics MUST update after a session ends, is recovered, or is deleted,
  without requiring an app restart.
- **FR-030**: Periods with no data MUST show zero usage and an empty state, not an error.

**CSV Export**

- **FR-031**: Users MUST be able to export the currently filtered statistics and the full
  session history to CSV files.
- **FR-032**: Exported rows MUST match the values shown in the app and MUST include session
  start, end, duration, downloaded GB, uploaded GB, total GB, connection, lifecycle status for
  every session state (active, interrupted, completed, or recovered), and drop-event count.
  Filtered exports MUST use period-attributed per-session values so that summing the exported
  rows equals the selected period's totals; full-history exports MUST use whole-session values.
  For filtered exports, "match the values shown" means the row values sum to the displayed period
  totals; for full-history exports, each row matches the whole-session detail view. A `scope`
  column MUST distinguish filtered (`period`) from full-history (`session`) rows, and open
  sessions MUST leave the end timestamp empty.
- **FR-033**: CSV exports MUST use UTF-8, label units in column headers, and open correctly in
  common spreadsheet applications.
- **FR-034**: Users MUST choose the export destination; existing files MUST NOT be
  overwritten without confirmation.
- **FR-035**: Export MUST work offline, MUST NOT modify stored data, and MUST report success
  or failure with the destination path or a clear error.

**Usage Alerts**

- **FR-036**: Users MUST be able to create, edit, enable, disable, and delete alert rules.
- **FR-037**: Each alert rule MUST define a usage threshold in GB and a period of session,
  day, week, or month.
- **FR-038**: When an enabled rule's threshold is crossed, the app MUST show a local desktop
  notification within 10 seconds.
- **FR-039**: Each rule MUST notify at most once per period, resetting when a new period
  begins.
- **FR-040**: Alert rules MUST persist across restarts; if a threshold was crossed while the
  app was closed, the next launch MUST indicate the exceeded rule without repeating the
  notification on every launch.
- **FR-041**: Alerts MUST use only local desktop notification mechanisms and MUST NOT depend
  on external services.
- **FR-042**: No alert rules are enabled by default.

**Baseline and Speed-Drop Detection**

- **FR-043**: The app MUST establish a typical download and upload speed baseline for the
  designated connection from observed speeds during active transfers, using a rolling
  average of about 60 seconds and excluding idle samples.
- **FR-044**: A baseline MUST require at least 10 minutes of active-traffic observations and
  MUST be displayed with the number of observations it is based on.
- **FR-045**: Users MUST be able to recalibrate or reset the baseline.
- **FR-046**: The app MUST detect a significant speed drop when the approximately 60-second
  rolling average remains at or below a configurable percentage of the baseline (default 50%)
  for a configurable duration (default 2 minutes), and the connection carried continuous
  active transfer throughout the evaluation window.
- **FR-047**: Idle periods, periods without continuous active transfer, and brief dips shorter
  than the configured duration MUST NOT be recorded as speed drops.
- **FR-048**: Each detected drop MUST be recorded with start time, observed speed, baseline
  speed, cumulative usage in the current cycle, and link-quality or signal context when the
  platform provides it; the event MUST be labeled as suspected throttling rather than a
  confirmed FUP event, and the user MUST be notified once.
- **FR-049**: A new drop event for the same ongoing degradation MUST NOT be recorded until
  speed recovers and drops again.

**FUP Correlation**

- **FR-050**: Users MUST be able to configure the usage cycle start day as any day from 1 to 31
  (default: first day of the calendar month). For months shorter than the configured day, the
  cycle boundary MUST clamp to the last day of that month. Users MUST be able to reset the cycle
  usage counter without deleting session history.
- **FR-051**: The app MUST display cumulative usage since the configured cycle start.
- **FR-052**: The correlation view MUST list every recorded suspected speed drop with its
  timestamp, observed speed, link-quality context when available, and cumulative cycle usage
  at the time of the drop.
- **FR-053**: When at least three suspected drop events are available, the app MUST present an
  estimated usage range at which drops have occurred, labeled explicitly as an estimate
  derived from observations.
- **FR-054**: With fewer than three drop events, the app MUST state that data is insufficient
  and MUST NOT present an estimate.
- **FR-055**: Correlation MUST work without the user knowing or entering the carrier's FUP
  limit, and the app MUST never present an estimate as a confirmed limit.

**Recovery**

- **FR-056**: On startup, the app MUST detect any session that did not end cleanly and mark
  it as interrupted.
- **FR-057**: For an interrupted session, the app MUST offer to resume the same session or
  finalize it at the last saved checkpoint.
- **FR-058**: Resuming MUST continue the existing session without resetting totals or
  creating a duplicate record.
- **FR-059**: Finalizing MUST end the session at its last checkpoint and mark it as recovered
  in history.
- **FR-060**: Recovery MUST record the recovery gap, exclude it from session duration and
  usage attribution, lose no more than 30 seconds of usage, and MUST NOT double-count any
  usage. The 30-second loss bound is the checkpoint interval; it is within the current
  uncommitted 60-second usage sample, and the 1-second live tick is never persisted.

**Interface and Experience**

- **FR-061**: The application MUST be a native Ubuntu desktop application with a modern,
  dark, minimal interface and MUST NOT require a browser or web server.
- **FR-062**: The interface MUST remain usable at a minimum window size of 1024×600 and MUST
  reflow cleanly when resized.
- **FR-063**: All primary actions (start, stop, view history, filter, export, configure
  alerts) MUST be reachable within three interactions from the main view.
- **FR-064**: Text and controls MUST meet WCAG 2.1 AA contrast, and primary functions MUST be
  operable by keyboard.
- **FR-065**: All timestamps MUST be displayed in local time and all quantities MUST show
  their units (GB, Mbps, hours/minutes/seconds).
- **FR-066**: The application MUST function completely without Internet access, except for
  the connection being monitored, and MUST NOT perform update checks, analytics, crash
  reporting, or any other outbound telemetry.

**Resource Efficiency**

- **FR-067**: During active monitoring, the app MUST stay within the release resource budget,
  initially defined as at most 200 MB of resident memory and at most 2% average CPU on the
  reference Ubuntu LTS test machine.
- **FR-068**: While idle with no active session, the app MUST use at most 1% average CPU and
  MUST NOT poll the network or disk in a busy loop.
- **FR-069**: Increasing history size MUST NOT degrade interface responsiveness beyond the
  performance targets in Success Criteria.

### Key Entities

- **Monitored Connection**: The network connection designated as the phone hotspot;
  attributes include display name, type, a stable identity used to recognize the same hotspot
  after reconnect, whether it is currently available, and when it was designated.
- **Monitoring Session**: One manual start-to-stop interval; attributes include start and end
  time, accumulated monitored duration, downloaded and uploaded bytes, state (active,
  completed, interrupted, recovered), monitored connection, and recovery metadata including
  recovery gaps and connection outages.
- **Usage Sample**: A persisted 60-second measurement of cumulative byte counters and observed
  speeds, used for statistics, period attribution, and baseline evidence. It is distinct from the
  in-memory 1-second live tick and from the 30-second recovery checkpoint.
- **Recovery Checkpoint**: The latest transactionally saved cumulative session state, written at
  most every 30 seconds, used to resume or finalize an interrupted session.
- **Speed Baseline**: Typical download and upload speed for a connection, based on a
  rolling average of about 60 seconds over active transfers, with the number of observations
  and the time it was established or recalibrated.
- **Speed Drop Event**: A sustained period below the baseline during continuous active
  transfer; attributes include start and end time, observed speed, baseline speed, link-quality
  or signal context when available, cumulative cycle usage, suspected status, and notification
  state.
- **Usage Cycle**: The user-configured period used for cumulative usage and FUP correlation;
  attributes include a configurable start day from 1 to 31, month-length clamping, and current
  cumulative usage.
- **Alert Rule**: A user-configured threshold; attributes include threshold GB, period
  (session, day, week, month), enabled state, and last-notified period.
- **Alert Event**: A record that a rule fired, with timestamp, rule, and usage value.
- **Application Settings**: User preferences including designated connection, cycle start,
  baseline thresholds, alert configuration, and window preferences; stored locally.

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: A new user can start monitoring within 10 seconds of launch using no more than
  three interactions and without external instructions.
- **SC-002**: Live totals and speeds refresh at least once per second and remain within ±2% of
  an independent reference measurement over a continuous 10-minute transfer.
- **SC-003**: 100% of completed sessions are present and queryable in history within 2 seconds,
  with the first page rendered in that time, and survive an app restart with identical values.
- **SC-004**: With a hotspot and a wired connection active simultaneously, 100% of counted
  usage belongs to the designated hotspot in repeated tests.
- **SC-005**: After an abrupt termination, the recovered session loses at most the last
  30 seconds of usage, excludes the recovery gap from its duration, and shows no duplicate
  usage.
- **SC-006**: Day, week, and month statistics for 12 months of history (up to 10,000
  sessions) load in under 2 seconds, with boundary attribution accurate to the recorded
  samples.
- **SC-007**: A 12-month CSV export completes in under 5 seconds and opens with correct
  columns and units in at least two common spreadsheet applications.
- **SC-008**: An enabled usage alert is delivered within 10 seconds of the threshold being
  crossed and fires at most once per rule per period.
- **SC-009**: A sustained speed drop meeting the configured criteria during continuous active
  transfer is detected within 2 minutes using the 60-second rolling average, while brief dips,
  idle periods, and periods without continuous active transfer produce no drop events in a
  24-hour observation period.
- **SC-010**: The correlation view shows observed usage at each drop and labels any threshold
  range as an estimate; it produces no estimate with fewer than three drops.
- **SC-011**: During monitoring, the app stays at or below 200 MB resident memory and 2%
  average CPU; when idle, at or below 1% average CPU on the reference Ubuntu LTS machine.
- **SC-012**: With the monitored connection disabled, all features except measurement remain
  usable and the app makes zero outbound network connections.
- **SC-013**: 90% of users in a moderated usability check can locate history, apply a
  day/week/month filter, and export a CSV on their first attempt.
- **SC-014**: Deleting a session removes its usage from every day, week, month, and correlation
  view immediately and consistently.
- **SC-015**: Hotspot loss is reflected in the user interface within 2 seconds, never causes
  traffic from another connection to be counted, and auto-resumes with unchanged totals when
  the same hotspot identity returns.

## Constitution Alignment *(v1.0.0)*

- **Native Ubuntu desktop (Principle I)**: FR-061 and SC-012 require a native app that runs
  without a browser or server.
- **Resource efficiency (Principle II)**: FR-067 to FR-069 and SC-011 define measurable RAM
  and CPU budgets and prohibit busy loops.
- **Modular, documented code (Principle III)**: The plan and tasks derived from this spec MUST
  document modules and schemas; this spec keeps measurement, persistence, and presentation
  behavior separately testable.
- **Privacy and local data (Principle IV)**: FR-024 and FR-066 keep all data local and forbid
  off-device transmission.
- **No external services or telemetry (Principle V)**: FR-041 and FR-066 forbid telemetry and
  external dependencies.
- **Reliable measurements (Principle VI)**: FR-008, FR-013, FR-028, FR-043 to FR-049, SC-002,
  SC-009, and SC-015 define accuracy, connection scoping, boundary attribution, and
  suspected-drop evidence.
- **SQLite persistence (Principle VII)**: FR-018 mandates local SQLite storage with automatic
  checkpoints; the 1-second live tick is never persisted, 60-second samples are persisted for
  statistics, and 30-second checkpoints are persisted for recovery.
- **Automated tests (Principle VIII)**: Measurement accuracy, boundary attribution, recovery,
  and persistence behaviors in this spec MUST be covered by automated tests in the plan.
- **Minimal dependencies (Principle IX)**: The plan MUST justify every runtime dependency
  against the native, offline, low-resource requirements.

## Assumptions

- The application measures the Ubuntu host's own traffic over the designated hotspot
  connection. Traffic from other phones, tablets, or computers sharing the same hotspot is
  outside the app's visibility and scope.
- The phone hotspot appears to Ubuntu as a Wi-Fi connection. The user explicitly designates
  the hotspot, distinguishing it from home Wi-Fi by name; the app may suggest plausible
  hotspot connections but never auto-selects one and does not attempt to inspect the phone.
- Hotspot suggestions use only locally observable connection traits such as connection type
  and network name; suggestions are advisory and never replace explicit user designation.
- The same hotspot is recognized by its network name combined with a stable connection
  identity. When that identity cannot be determined reliably, the app requires user
  confirmation instead of resuming automatically.
- The carrier plan is unlimited with an unknown FUP threshold. The app discovers evidence of
  throttling observationally; no carrier API, portal login, or prior knowledge is available.
- The FUP threshold is evaluated by the carrier over a billing cycle. The user can set the
  cycle start date; the default is the first day of the calendar month.
- "Significant drop" defaults to 50% below the established baseline sustained for 2 minutes;
  both values are user-configurable.
- A baseline requires at least 10 minutes of active-traffic observations and is based on
  recent typical speeds rather than a single sample.
- Live speed uses a rolling average of about 3 seconds, while baseline and drop evaluation use
  a rolling average of about 60 seconds; samples with no active transfer are excluded from
  speed statistics.
- A speed drop is evaluated only during continuous active transfer. Idle periods and periods
  without continuous active transfer do not produce drop events. Locally degraded link
  conditions are recorded as context and are not by themselves proof of FUP throttling; every
  recorded drop remains labeled as suspected.
- Link-quality or signal information is used only when the platform exposes it locally; its
  absence does not block detection but is shown as unavailable.
- Usage is displayed in decimal gigabytes and speeds in decimal megabits per second, matching
  common carrier and desktop conventions.
- History is retained indefinitely until the user deletes sessions; there is no automatic
  purge.
- All timestamps and period boundaries use the user's local time zone, with weeks starting on
  Monday.
- Alerts use Ubuntu's local desktop notification mechanism; no email, SMS, or remote push is
  involved.
- The app runs as an unprivileged desktop process. It does not require root, a kernel module,
  packet capture of other devices, or router access.
- The app is single-user and single-machine; multi-user sync and remote access are out of
  scope.
- Ubuntu LTS on x86-64 is the initial supported platform; other distributions are
  best-effort.

## Out of Scope

- Measuring traffic of other devices connected to the same phone hotspot.
- Reading carrier portals, APIs, or account data to learn the FUP limit.
- Blocking, shaping, or otherwise controlling network traffic.
- Automatic switching between connections or failover.
- Cloud sync, user accounts, remote dashboards, or mobile companion apps.
- Per-application or per-destination traffic breakdown.
- Billing reconciliation or carrier invoice import.
