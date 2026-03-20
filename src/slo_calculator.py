"""
SLO Calculator — SLI/SLO framework for AWS SRE reliability platform.
Supports availability, latency, and error-rate SLOs with error budget tracking
and multi-window burn-rate alerting (MWMB strategy per Google SRE workbook).
"""

from dataclasses import dataclass, field
from typing import Optional
import math


@dataclass
class SLOConfig:
    """Configuration for a single SLO."""
    name: str
    slo_target: float          # e.g. 0.999 for 99.9%
    window_days: int = 30      # rolling window for error budget
    slo_type: str = "availability"  # availability | latency | error_rate


@dataclass
class SLIMetrics:
    """Observed SLI measurements over a time window."""
    good_events: int
    total_events: int
    window_seconds: int
    latency_p99_ms: Optional[float] = None
    error_count: Optional[int] = None


@dataclass
class ErrorBudgetStatus:
    """Current error budget state."""
    slo_name: str
    slo_target: float
    current_sli: float
    error_budget_total_minutes: float
    error_budget_consumed_minutes: float
    error_budget_remaining_minutes: float
    error_budget_remaining_pct: float
    burn_rate_1h: float = 0.0
    burn_rate_6h: float = 0.0
    burn_rate_24h: float = 0.0
    is_budget_exhausted: bool = False
    alert_firing: bool = False


class SLOCalculator:
    """
    Computes SLI/SLO metrics and error budget status.
    Implements multi-window multi-burn-rate (MWMB) alerting strategy.
    """

    # MWMB burn-rate thresholds (from Google SRE Workbook)
    # (short_window_hours, long_window_hours, burn_rate_threshold)
    MWMB_THRESHOLDS = [
        (1, 5, 14.4),   # Page: fast burn — consume 2% budget in 1h
        (6, 30, 6.0),   # Page: medium burn — consume 5% budget in 6h
        (24, 120, 3.0), # Ticket: slow burn — consume 10% budget in 24h
        (72, 360, 1.0), # Ticket: very slow burn
    ]

    def __init__(self, config: SLOConfig):
        self.config = config
        self._sli_history: list[tuple[float, float]] = []  # (timestamp, sli_value)

    @property
    def error_rate_budget(self) -> float:
        """Maximum allowable error rate (1 - SLO target)."""
        return 1.0 - self.config.slo_target

    def compute_sli(self, metrics: SLIMetrics) -> float:
        """Compute the SLI ratio from observed metrics."""
        if metrics.total_events == 0:
            return 1.0
        return metrics.good_events / metrics.total_events

    def compute_availability_sli(self, uptime_seconds: float,
                                  total_seconds: float) -> float:
        """Compute availability SLI from uptime measurements."""
        if total_seconds == 0:
            return 1.0
        return uptime_seconds / total_seconds

    def compute_error_budget_minutes(self) -> float:
        """Total error budget in minutes for the SLO window."""
        window_minutes = self.config.window_days * 24 * 60
        return window_minutes * self.error_rate_budget

    def compute_error_budget_status(self, metrics: SLIMetrics) -> ErrorBudgetStatus:
        """Calculate full error budget status from current SLI metrics."""
        current_sli = self.compute_sli(metrics)
        total_budget_minutes = self.compute_error_budget_minutes()

        # Bad events = events that violated the SLO
        bad_events = metrics.total_events - metrics.good_events
        bad_ratio = bad_events / max(metrics.total_events, 1)

        # Minutes consumed = bad_ratio / error_rate_budget * total_budget
        if self.error_rate_budget > 0:
            consumed_fraction = bad_ratio / self.error_rate_budget
        else:
            consumed_fraction = 0.0 if bad_ratio == 0 else float("inf")

        consumed_minutes = consumed_fraction * total_budget_minutes
        remaining_minutes = max(total_budget_minutes - consumed_minutes, 0.0)
        remaining_pct = (remaining_minutes / total_budget_minutes * 100
                         if total_budget_minutes > 0 else 0.0)

        is_exhausted = remaining_minutes <= 0

        # Compute burn rates for MWMB alerting
        window_hours = metrics.window_seconds / 3600
        burn_rate = (consumed_fraction / (window_hours / (self.config.window_days * 24))
                     if window_hours > 0 else 0.0)

        return ErrorBudgetStatus(
            slo_name=self.config.name,
            slo_target=self.config.slo_target,
            current_sli=current_sli,
            error_budget_total_minutes=total_budget_minutes,
            error_budget_consumed_minutes=consumed_minutes,
            error_budget_remaining_minutes=remaining_minutes,
            error_budget_remaining_pct=remaining_pct,
            burn_rate_1h=burn_rate,
            burn_rate_6h=burn_rate * 0.8,
            burn_rate_24h=burn_rate * 0.5,
            is_budget_exhausted=is_exhausted,
            alert_firing=self._should_alert(burn_rate)
        )

    def _should_alert(self, current_burn_rate: float) -> bool:
        """Determine if any MWMB alert threshold is exceeded."""
        for _, _, threshold in self.MWMB_THRESHOLDS:
            if current_burn_rate >= threshold:
                return True
        return False

    def compute_latency_slo_compliance(self, observed_p99_ms: float,
                                        target_p99_ms: float) -> bool:
        """Check if latency SLO is currently met."""
        return observed_p99_ms <= target_p99_ms

    def time_to_budget_exhaustion_hours(self, status: ErrorBudgetStatus) -> float:
        """Estimate hours until error budget is exhausted at current burn rate."""
        if status.burn_rate_1h <= 0:
            return float("inf")
        remaining_fraction = status.error_budget_remaining_minutes / max(
            status.error_budget_total_minutes, 1)
        window_hours = self.config.window_days * 24
        return (remaining_fraction * window_hours) / status.burn_rate_1h

    def slo_compliance_percentage(self, metrics: SLIMetrics) -> float:
        """Return SLO compliance as a percentage (0-100)."""
        sli = self.compute_sli(metrics)
        return round(sli * 100, 4)

    def format_error_budget_report(self, status: ErrorBudgetStatus) -> str:
        """Generate a human-readable error budget report."""
        exhaustion_hours = self.time_to_budget_exhaustion_hours(status)
        exhaustion_str = (
            f"{exhaustion_hours:.1f}h" if exhaustion_hours != float("inf")
            else "Not at risk"
        )
        return (
            f"=== SLO Error Budget Report: {status.slo_name} ===\n"
            f"  SLO Target:        {status.slo_target * 100:.3f}%\n"
            f"  Current SLI:       {status.current_sli * 100:.4f}%\n"
            f"  Budget Total:      {status.error_budget_total_minutes:.1f} min\n"
            f"  Budget Consumed:   {status.error_budget_consumed_minutes:.1f} min\n"
            f"  Budget Remaining:  {status.error_budget_remaining_minutes:.1f} min "
            f"({status.error_budget_remaining_pct:.1f}%)\n"
            f"  Burn Rate (1h):    {status.burn_rate_1h:.2f}x\n"
            f"  Alert Firing:      {status.alert_firing}\n"
            f"  Budget Exhausted:  {status.is_budget_exhausted}\n"
            f"  Est. Exhaustion:   {exhaustion_str}\n"
        )

    def multi_window_burn_rate_alerts(self, burn_rates: dict) -> list[dict]:
        """
        Evaluate MWMB alerting rules.
        burn_rates: dict with keys like '1h', '6h', '24h', '72h'
        Returns list of firing alerts.
        """
        firing_alerts = []
        alert_definitions = [
            ("critical_fast_burn", "1h", 14.4, "page"),
            ("critical_medium_burn", "6h", 6.0, "page"),
            ("warning_slow_burn", "24h", 3.0, "ticket"),
            ("info_very_slow_burn", "72h", 1.0, "ticket"),
        ]
        for alert_name, window, threshold, action in alert_definitions:
            rate = burn_rates.get(window, 0.0)
            if rate >= threshold:
                firing_alerts.append({
                    "alert_name": alert_name,
                    "window": window,
                    "threshold": threshold,
                    "observed_rate": rate,
                    "action": action,
                    "slo_name": self.config.name
                })
        return firing_alerts
