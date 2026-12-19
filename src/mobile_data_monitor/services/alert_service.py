"""Usage-alert evaluation over in-memory period totals seeded from SQLite.

Evaluation runs at most every five seconds. A rule fires at most once per period
because the event insert and the ``last_notified_period_key`` update share one
transaction. Rules whose threshold was crossed while the app was closed produce an
in-app indication on startup instead of a late notification.
"""

from __future__ import annotations

from ..domain.alert_rules import (
    ALERT_PERIODS,
    AlertEvaluation,
    alert_period_key,
    evaluate_rules,
    metric_usage,
    validate_alert_metric,
)
from ..domain.models import AlertEvent, AlertRule
from ..domain.periods import period_for
from ..domain.units import resolve_timezone
from .clock import Clock, SystemClock
from .repository import Repository

EVALUATION_INTERVAL_SECONDS = 5


class AlertService:
    """Own alert-rule CRUD, period totals, and once-per-period firing."""

    def __init__(
        self,
        repository: Repository,
        notifier=None,
        clock: Clock | None = None,
        tz=None,
        session_service=None,
    ) -> None:
        self.repository = repository
        self.notifier = notifier
        self.clock = clock or SystemClock()
        self.tz = resolve_timezone(tz)
        self.session_service = session_service
        self._usage_cache: dict[str, tuple[int, int]] = {}
        self._last_evaluation_boottime: float | None = None
        self._exceeded: dict[int, AlertEvaluation] = {}
        self._last_live_rx: int | None = None
        self._last_live_tx: int | None = None
        self._last_session_id: int | None = None

    # -- clock and keys ------------------------------------------------

    def now_utc(self, now_utc: str | None = None) -> str:
        """Return an injected timestamp or the clock's current UTC time."""
        return now_utc or self.clock.now_utc_iso()

    def _session_id(self) -> int | None:
        if self.session_service is not None and self.session_service.is_active:
            session = self.session_service.active_session
            if session is not None:
                return session.id
        session = self.repository.get_open_session()
        return session.id if session is not None else None

    def period_key_for(self, rule: AlertRule, now_utc: str | None = None) -> str:
        """Return the rule's current period key."""
        now_iso = self.now_utc(now_utc)
        return alert_period_key(
            rule.period, now_iso, session_id=self._session_id(), tz=self.tz
        )

    # -- period totals -------------------------------------------------

    def _seed_period(self, period: str, now_iso: str) -> tuple[int, int]:
        selected = period_for(now_iso, period, self.tz)
        stats = self.repository.period_statistics(selected, now_utc=now_iso)
        return stats.rx_bytes, stats.tx_bytes

    def session_usage_pair(self) -> tuple[int, int]:
        """Return the current or last open session's (downloaded, uploaded)."""
        if self.session_service is not None and self.session_service.is_active:
            snapshot = self.session_service.get_snapshot()
            return snapshot.rx_bytes, snapshot.tx_bytes
        session = self.repository.get_open_session()
        if session is None:
            return 0, 0
        return session.rx_bytes, session.tx_bytes

    def session_usage_bytes(self) -> int:
        """Return the current or last open session's live total."""
        downloaded, uploaded = self.session_usage_pair()
        return downloaded + uploaded

    def _period_pair(self, period: str, now_iso: str) -> tuple[int, int]:
        if period == "session":
            return self.session_usage_pair()
        key = alert_period_key(period, now_iso, tz=self.tz)
        if key not in self._usage_cache:
            self._usage_cache[key] = self._seed_period(period, now_iso)
        return self._usage_cache[key]

    def usage_bytes(
        self, period: str, now_utc: str | None = None, metric: str = "total"
    ) -> int:
        """Return usage for an alert period and metric, seeded from SQLite."""
        if period not in ALERT_PERIODS:
            raise ValueError(f"unknown alert period: {period!r}")
        validate_alert_metric(metric)
        now_iso = self.now_utc(now_utc)
        downloaded, uploaded = self._period_pair(period, now_iso)
        return metric_usage(downloaded, uploaded, metric)

    def add_traffic(
        self,
        rx_delta: int,
        tx_delta: int,
        now_utc: str | None = None,
    ) -> None:
        """Add live downloaded/uploaded deltas to the current period totals."""
        if rx_delta <= 0 and tx_delta <= 0:
            return
        now_iso = self.now_utc(now_utc)
        for period in ("day", "week", "month"):
            key = alert_period_key(period, now_iso, tz=self.tz)
            if key not in self._usage_cache:
                self._usage_cache[key] = self._seed_period(period, now_iso)
            downloaded, uploaded = self._usage_cache[key]
            self._usage_cache[key] = (
                downloaded + max(0, int(rx_delta)),
                uploaded + max(0, int(tx_delta)),
            )

    def add_usage(self, delta_bytes: int, now_utc: str | None = None) -> None:
        """Add a total byte delta (convenience for callers without a split)."""
        if delta_bytes <= 0:
            return
        self.add_traffic(delta_bytes, 0, now_utc)

    def observe_snapshot(self, snapshot) -> int:
        """Feed a live snapshot and return the newly measured total delta."""
        session_id = getattr(snapshot, "session_id", None)
        downloaded = int(getattr(snapshot, "rx_bytes", 0))
        uploaded = int(getattr(snapshot, "tx_bytes", 0))
        if session_id != self._last_session_id:
            self._last_session_id = session_id
            self._last_live_rx = downloaded
            self._last_live_tx = uploaded
            return 0
        previous_rx = self._last_live_rx or 0
        previous_tx = self._last_live_tx or 0
        self._last_live_rx = downloaded
        self._last_live_tx = uploaded
        rx_delta = max(0, downloaded - previous_rx)
        tx_delta = max(0, uploaded - previous_tx)
        self.add_traffic(rx_delta, tx_delta)
        return rx_delta + tx_delta

    def reset_usage_cache(self) -> None:
        """Discard live totals after a stop, recovery, or deletion."""
        self._usage_cache.clear()
        self._last_live_rx = None
        self._last_live_tx = None
        self._last_session_id = None

    def _usage_for(self, rule: AlertRule, key: str, now_iso: str) -> int:
        if rule.period == "session":
            if key == "session:none":
                return 0
            session_id = int(key.split(":", 1)[1])
            active = self._session_id()
            if active == session_id and self.session_service is not None:
                if self.session_service.is_active:
                    snapshot = self.session_service.get_snapshot()
                    return metric_usage(
                        snapshot.rx_bytes, snapshot.tx_bytes, rule.metric
                    )
            stored = self.repository.get_session(session_id)
            if stored is None:
                return 0
            return metric_usage(stored.rx_bytes, stored.tx_bytes, rule.metric)
        if key not in self._usage_cache:
            self._usage_cache[key] = self._seed_period(rule.period, now_iso)
        downloaded, uploaded = self._usage_cache[key]
        return metric_usage(downloaded, uploaded, rule.metric)

    # -- evaluation ----------------------------------------------------

    def _evaluation_due(self) -> bool:
        if self._last_evaluation_boottime is None:
            return True
        return (
            self.clock.boottime() - self._last_evaluation_boottime
            >= EVALUATION_INTERVAL_SECONDS
        )

    def evaluate(
        self, now_utc: str | None = None, force: bool = False
    ) -> list[AlertEvent]:
        """Evaluate enabled rules, at most once per five seconds unless forced."""
        if not force and not self._evaluation_due():
            return []
        self._last_evaluation_boottime = self.clock.boottime()
        now_iso = self.now_utc(now_utc)
        rules = self.repository.list_alert_rules()
        by_id = {rule.id: rule for rule in rules}
        evaluations = evaluate_rules(
            rules,
            key_for=lambda rule: self.period_key_for(rule, now_iso),
            usage_for=lambda rule, key: self._usage_for(rule, key, now_iso),
        )
        fired: list[AlertEvent] = []
        for evaluation in evaluations:
            rule = by_id[evaluation.rule_id]
            event = self.repository.record_alert_fired(
                rule,
                evaluation.period_key,
                evaluation.usage_bytes,
                now_iso,
            )
            if event is None:
                continue
            if self.notifier is not None:
                self.notifier.usage_alert(
                    rule, evaluation.period_key, evaluation.usage_bytes
                )
            fired.append(event)
        return fired

    def check_exceeded_on_startup(
        self, now_utc: str | None = None
    ) -> list[AlertRule]:
        """Mark already-exceeded rules for the in-app indicator without notifying."""
        now_iso = self.now_utc(now_utc)
        rules = self.repository.list_alert_rules()
        by_id = {rule.id: rule for rule in rules}
        evaluations = evaluate_rules(
            rules,
            key_for=lambda rule: self.period_key_for(rule, now_iso),
            usage_for=lambda rule, key: self._usage_for(rule, key, now_iso),
        )
        self._exceeded = {item.rule_id: item for item in evaluations}
        return [by_id[item.rule_id] for item in evaluations]

    @property
    def exceeded_evaluations(self) -> tuple[AlertEvaluation, ...]:
        """Return exceeded rules detected at startup, newest evaluation first."""
        return tuple(self._exceeded.values())

    def clear_exceeded(self) -> None:
        """Dismiss the in-app exceeded indicator."""
        self._exceeded.clear()

    # -- rule CRUD -----------------------------------------------------

    def create_rule(
        self,
        threshold_bytes: int,
        period: str,
        enabled: bool = True,
        now_utc: str | None = None,
        metric: str = "total",
    ) -> AlertRule:
        """Create and persist one alert rule."""
        if period not in ALERT_PERIODS:
            raise ValueError(f"unknown alert period: {period!r}")
        validate_alert_metric(metric)
        now_iso = self.now_utc(now_utc)
        rule = AlertRule(
            threshold_bytes=int(threshold_bytes),
            period=period,
            enabled=1 if enabled else 0,
            metric=metric,
            created_at_utc=now_iso,
            updated_at_utc=now_iso,
        )
        return self.repository.insert_alert_rule(rule)

    def update_rule(
        self,
        rule: AlertRule,
        threshold_bytes: int | None = None,
        period: str | None = None,
        enabled: bool | None = None,
        now_utc: str | None = None,
        metric: str | None = None,
    ) -> AlertRule:
        """Update editable rule fields and persist them."""
        if threshold_bytes is not None:
            rule.threshold_bytes = int(threshold_bytes)
        if period is not None:
            if period not in ALERT_PERIODS:
                raise ValueError(f"unknown alert period: {period!r}")
            rule.period = period
        if enabled is not None:
            rule.enabled = 1 if enabled else 0
        if metric is not None:
            rule.metric = validate_alert_metric(metric)
        rule.updated_at_utc = self.now_utc(now_utc)
        return self.repository.update_alert_rule(rule)

    def delete_rule(self, rule_id: int) -> bool:
        """Delete a rule and its events."""
        return self.repository.delete_alert_rule(rule_id)

    def list_rules(self) -> list[AlertRule]:
        """Return every persisted rule."""
        return self.repository.list_alert_rules()

    def list_events(self, rule_id: int | None = None) -> list[AlertEvent]:
        """Return persisted alert events, optionally for one rule."""
        return self.repository.list_alert_events(rule_id)


__all__ = ["EVALUATION_INTERVAL_SECONDS", "AlertService"]
