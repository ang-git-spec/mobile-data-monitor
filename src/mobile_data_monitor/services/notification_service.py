"""Local desktop notifications through Gio, with an in-app fallback.

Only the local desktop notification system is used: there is no email, SMS, push
service, webhook, or external account. Every notification has a stable identifier so
the same event can never be delivered twice in one period, outage, or session.
"""

from __future__ import annotations

import gi

gi.require_version("Gio", "2.0")

from gi.repository import Gio  # noqa: E402

from ..domain.alert_rules import (  # noqa: E402
    alert_period_phrase,
    format_alert_amount,
)
from ..domain.units import format_mbps  # noqa: E402

APP_ID = "io.github.mobiledatamonitor.MobileDataMonitor"


class NotificationService:
    """Deliver contract-defined notifications and record what was sent.

    ``application`` only needs a ``send_notification(notification_id, notification)``
    method (``Gtk.Application`` provides it). When it is missing or fails, ``fallback``
    receives the same title/body for an in-app banner and alert history.
    """

    def __init__(self, application=None, fallback=None) -> None:
        self.application = application
        self.fallback = fallback
        self.sent: list[dict[str, object]] = []
        self.last_error: str | None = None
        self._sent_ids: set[str] = set()
        self._lost_sessions: set[int] = set()

    # -- generic sending ----------------------------------------------

    @property
    def sent_ids(self) -> tuple[str, ...]:
        """Return delivered or recorded notification identifiers in order."""
        return tuple(str(item["id"]) for item in self.sent)

    def send(
        self,
        notification_id: str,
        title: str,
        body: str,
        priority=None,
        kind: str = "info",
    ) -> bool:
        """Send once per identifier; returns True when the desktop accepted it."""
        if notification_id in self._sent_ids:
            return False
        delivered = False
        if self.application is not None and hasattr(
            self.application, "send_notification"
        ):
            notification = Gio.Notification.new(title)
            notification.set_body(body)
            if priority is not None:
                notification.set_priority(priority)
            try:
                self.application.send_notification(notification_id, notification)
                delivered = True
            except Exception as exc:  # notification daemon unavailable
                self.last_error = str(exc)
        if not delivered:
            self._send_fallback(title, body, kind)
        self._sent_ids.add(notification_id)
        self.sent.append(
            {
                "id": notification_id,
                "title": title,
                "body": body,
                "priority": priority,
                "kind": kind,
                "delivered": delivered,
                "fallback": not delivered,
            }
        )
        return delivered

    def _send_fallback(self, title: str, body: str, kind: str) -> None:
        if self.fallback is None:
            return
        if hasattr(self.fallback, "notify"):
            self.fallback.notify(title, body, kind=kind)
        else:
            self.fallback(title, body, kind=kind)

    # -- contract notification kinds -----------------------------------

    def usage_alert(self, rule, period_key: str, usage_bytes: int) -> str | None:
        """Send a once-per-period usage alert for one rule."""
        if rule.id is None:
            return None
        notification_id = f"alert-rule-{rule.id}-{period_key}"
        metric_suffix = {
            "total": "",
            "download": " downloaded",
            "upload": " uploaded",
        }[rule.metric]
        body = (
            f"You reached {format_alert_amount(rule.threshold_bytes)}"
            f"{metric_suffix} for {alert_period_phrase(rule.period)}."
        )
        self.send(
            notification_id,
            "Data usage alert",
            body,
            priority=Gio.NotificationPriority.NORMAL,
            kind="usage_alert",
        )
        return notification_id

    def suspected_drop(self, event) -> str | None:
        """Send the standardized suspected-speed-drop notification for one event."""
        if event.id is None:
            return None
        notification_id = f"drop-{event.id}"
        direction = "download" if event.direction == "down" else "upload"
        body = (
            f"Suspected drop: {direction} speed "
            f"{format_mbps(event.observed_mbps)} "
            f"(baseline {format_mbps(event.baseline_mbps)})."
        )
        self.send(
            notification_id,
            "Suspected speed drop",
            body,
            priority=Gio.NotificationPriority.NORMAL,
            kind="suspected_drop",
        )
        return notification_id

    def recovery_prompt(self, session_id: int) -> str:
        """Send the high-priority once-per-session recovery prompt."""
        notification_id = f"recovery-{int(session_id)}"
        self.send(
            notification_id,
            "Unfinished session found",
            "A previous session was interrupted. Resume or finalize it.",
            priority=Gio.NotificationPriority.HIGH,
            kind="recovery_prompt",
        )
        return notification_id

    def connection_lost(self, session_id: int) -> str:
        """Send one notification per hotspot outage, not once per retry."""
        notification_id = f"connection-lost-{int(session_id)}"
        if int(session_id) in self._lost_sessions:
            return notification_id
        self._lost_sessions.add(int(session_id))
        self.send(
            notification_id,
            "Hotspot disconnected",
            "Counting is paused. Reconnect the designated hotspot.",
            priority=Gio.NotificationPriority.NORMAL,
            kind="connection_lost",
        )
        return notification_id

    def connection_restored(self, session_id: int) -> None:
        """Allow a later outage in the same session to notify again."""
        self._lost_sessions.discard(int(session_id))
        self._sent_ids.discard(f"connection-lost-{int(session_id)}")

    # -- SessionService notifier compatibility -------------------------

    def notify(self, title: str, body: str, kind: str = "info", **context) -> None:
        """Adapt SessionService notifications to stable identifiers."""
        session_id = context.get("session_id")
        if kind == "connection_lost" and session_id is not None:
            self.connection_lost(int(session_id))
            return
        if kind == "connection_restored" and session_id is not None:
            self.connection_restored(int(session_id))
            return
        identifier = f"{kind}-{len(self.sent)}"
        self.send(identifier, title, body, kind=kind)


__all__ = ["APP_ID", "NotificationService"]
