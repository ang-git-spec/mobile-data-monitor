# Contract: Local Desktop Notifications

**Feature**: `specs/001-mobile-data-usage-monitor`
**Type**: Local user-facing notification
**Provider**: GTK 4 / Gio notification API
**Consumer**: `services/alert_service.py`, `ui/*`

## Purpose

Inform the user about usage alerts and suspected speed drops using only the local Ubuntu
desktop notification system. No email, SMS, push service, webhook, or external account is
involved.

## Mechanism

- Use `Gio.Notification` created by the GTK application and delivered with
  `Gtk.Application.send_notification(notification_id, notification)`.
- Application ID: `io.github.mobiledatamonitor.MobileDataMonitor` (provisional; final ID must
  match the installed `.desktop` file).
- The app must be packaged with a desktop entry so the notification daemon can associate the
  notification with the application.
- If desktop notifications are unavailable (for example, running from source without an
  installed desktop entry), fall back to an in-app banner and local alert history.

## Notification kinds

| Kind | Notification ID pattern | Title | Body | Priority |
|------|-------------------------|-------|------|----------|
| Usage alert | `alert-rule-<id>-<period_key>` | `Data usage alert` | `You reached 5.0 GB for today.` | Normal |
| Suspected speed drop | `drop-<event_id>` | `Suspected speed drop` | `Suspected drop: download speed 0.8 Mbps (baseline 12.4 Mbps).` | Normal |
| Recovery prompt | `recovery-<session_id>` | `Unfinished session found` | `A previous session was interrupted. Resume or finalize it.` | High |
| Connection lost | `connection-lost-<session_id>` | `Hotspot disconnected` | `Counting is paused. Reconnect the designated hotspot.` | Normal |

- Bodies must use the same formatting and units as the UI.
- Speed-drop notifications must say "possible" or "suspected"; they must never claim a
  confirmed carrier action.
- No packet content, browsing data, or device identifiers appear in notifications.

## Rate limiting

- Each usage alert rule sends at most one notification per period. The period key is recorded in
  `alert_events` with a uniqueness constraint.
- Each suspected drop sends one notification at event creation; a new notification requires
  recovery and a new event.
- Connection-loss notification is sent once per outage, not once per retry.
- Recovery prompt is shown once per interrupted session.
- The app must not send a notification for a threshold that was already exceeded while it was
  closed; show an in-app indication on startup instead.

## Failure handling

| Condition | Required behavior |
|-----------|-------------------|
| Notification daemon unavailable | Log locally; show the in-app banner; keep the alert event |
| Desktop entry not installed | Use the in-app banner; quickstart explains how to test notifications |
| Permission denied by desktop | Do not retry in a loop; surface a one-time in-app message |
| App not running | No notification is possible; on next start, show exceeded rules in-app |

## Test contract

Tests replace the notification sender with a fake that records:

- notification ID, title, body, and priority,
- the number of sends per period,
- whether an in-app fallback was requested.

Tests must verify once-per-period behavior, suspected wording for speed drops, no notification
when disabled, recovery-prompt and connection-lost notifications are sent once per event/outage,
and no external network calls.
