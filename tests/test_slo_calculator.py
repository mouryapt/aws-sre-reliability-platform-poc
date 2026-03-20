"""
Tests for SLOCalculator — SLI/SLO calculation and error budget tracking.
30 tests covering core SLO arithmetic, error budget, MWMB alerting, and edge cases.
"""

import math
import pytest
from src.slo_calculator import SLOCalculator, SLOConfig, SLIMetrics, ErrorBudgetStatus


# ── Fixtures ──────────────────────────────────────────────────────────────────

@pytest.fixture
def standard_config():
    return SLOConfig(name="api-availability", slo_target=0.999, window_days=30)


@pytest.fixture
def high_availability_config():
    return SLOConfig(name="payment-api", slo_target=0.9999, window_days=30)


@pytest.fixture
def loose_config():
    return SLOConfig(name="batch-processor", slo_target=0.95, window_days=30)


@pytest.fixture
def calc(standard_config):
    return SLOCalculator(standard_config)


@pytest.fixture
def perfect_metrics():
    return SLIMetrics(good_events=100_000, total_events=100_000, window_seconds=3600)


@pytest.fixture
def good_metrics():
    """99.95% availability — within SLO."""
    return SLIMetrics(good_events=99_950, total_events=100_000, window_seconds=3600)


@pytest.fixture
def breached_metrics():
    """99.5% availability — outside 99.9% SLO."""
    return SLIMetrics(good_events=99_500, total_events=100_000, window_seconds=3600)


@pytest.fixture
def severely_breached_metrics():
    """90% availability — well outside SLO."""
    return SLIMetrics(good_events=90_000, total_events=100_000, window_seconds=3600)


# ── Test: compute_sli ─────────────────────────────────────────────────────────

def test_compute_sli_perfect(calc, perfect_metrics):
    assert calc.compute_sli(perfect_metrics) == 1.0


def test_compute_sli_good(calc, good_metrics):
    assert calc.compute_sli(good_metrics) == pytest.approx(0.9995)


def test_compute_sli_breached(calc, breached_metrics):
    assert calc.compute_sli(breached_metrics) == pytest.approx(0.995)


def test_compute_sli_zero_total_events(calc):
    metrics = SLIMetrics(good_events=0, total_events=0, window_seconds=3600)
    assert calc.compute_sli(metrics) == 1.0


def test_compute_sli_no_good_events(calc):
    metrics = SLIMetrics(good_events=0, total_events=1000, window_seconds=3600)
    assert calc.compute_sli(metrics) == 0.0


# ── Test: error_rate_budget ───────────────────────────────────────────────────

def test_error_rate_budget_999(calc):
    assert calc.error_rate_budget == pytest.approx(0.001)


def test_error_rate_budget_9999(high_availability_config):
    calc = SLOCalculator(high_availability_config)
    assert calc.error_rate_budget == pytest.approx(0.0001)


def test_error_rate_budget_95(loose_config):
    calc = SLOCalculator(loose_config)
    assert calc.error_rate_budget == pytest.approx(0.05)


# ── Test: compute_error_budget_minutes ────────────────────────────────────────

def test_error_budget_minutes_999(calc):
    # 30 days * 24h * 60min * 0.001 = 43.2 minutes
    assert calc.compute_error_budget_minutes() == pytest.approx(43.2)


def test_error_budget_minutes_9999(high_availability_config):
    calc = SLOCalculator(high_availability_config)
    # 30 days * 24h * 60min * 0.0001 = 4.32 minutes
    assert calc.compute_error_budget_minutes() == pytest.approx(4.32)


def test_error_budget_minutes_scales_with_window():
    config = SLOConfig(name="test", slo_target=0.999, window_days=7)
    calc = SLOCalculator(config)
    expected = 7 * 24 * 60 * 0.001
    assert calc.compute_error_budget_minutes() == pytest.approx(expected)


# ── Test: compute_error_budget_status ─────────────────────────────────────────

def test_budget_status_perfect_metrics(calc, perfect_metrics):
    status = calc.compute_error_budget_status(perfect_metrics)
    assert status.current_sli == 1.0
    assert status.error_budget_consumed_minutes == pytest.approx(0.0)
    assert status.error_budget_remaining_pct == pytest.approx(100.0)
    assert not status.is_budget_exhausted


def test_budget_status_within_slo(calc, good_metrics):
    status = calc.compute_error_budget_status(good_metrics)
    assert status.current_sli == pytest.approx(0.9995)
    assert not status.is_budget_exhausted
    assert status.error_budget_remaining_minutes > 0


def test_budget_status_slo_name(calc, good_metrics):
    status = calc.compute_error_budget_status(good_metrics)
    assert status.slo_name == "api-availability"


def test_budget_status_slo_target(calc, good_metrics):
    status = calc.compute_error_budget_status(good_metrics)
    assert status.slo_target == pytest.approx(0.999)


def test_budget_status_exhausted_when_severely_breached(calc, severely_breached_metrics):
    status = calc.compute_error_budget_status(severely_breached_metrics)
    assert status.is_budget_exhausted or status.error_budget_remaining_pct < 1.0


def test_budget_remaining_plus_consumed_equals_total(calc, good_metrics):
    status = calc.compute_error_budget_status(good_metrics)
    total = status.error_budget_total_minutes
    consumed = status.error_budget_consumed_minutes
    remaining = status.error_budget_remaining_minutes
    assert consumed + remaining == pytest.approx(total, abs=0.1)


# ── Test: slo_compliance_percentage ───────────────────────────────────────────

def test_compliance_pct_perfect(calc, perfect_metrics):
    assert calc.slo_compliance_percentage(perfect_metrics) == pytest.approx(100.0)


def test_compliance_pct_breached(calc, breached_metrics):
    pct = calc.slo_compliance_percentage(breached_metrics)
    assert pct == pytest.approx(99.5, abs=0.01)


# ── Test: compute_availability_sli ────────────────────────────────────────────

def test_availability_sli_perfect(calc):
    assert calc.compute_availability_sli(86400, 86400) == 1.0


def test_availability_sli_zero_uptime(calc):
    assert calc.compute_availability_sli(0, 86400) == 0.0


def test_availability_sli_zero_total(calc):
    assert calc.compute_availability_sli(0, 0) == 1.0


def test_availability_sli_partial(calc):
    # 99.9% uptime
    assert calc.compute_availability_sli(86313.6, 86400) == pytest.approx(0.999, rel=1e-3)


# ── Test: compute_latency_slo_compliance ──────────────────────────────────────

def test_latency_slo_met(calc):
    assert calc.compute_latency_slo_compliance(250.0, 500.0) is True


def test_latency_slo_exactly_at_boundary(calc):
    assert calc.compute_latency_slo_compliance(500.0, 500.0) is True


def test_latency_slo_breached(calc):
    assert calc.compute_latency_slo_compliance(501.0, 500.0) is False


# ── Test: multi_window_burn_rate_alerts ───────────────────────────────────────

def test_mwmb_no_alerts_when_normal(calc):
    burn_rates = {"1h": 0.5, "6h": 0.3, "24h": 0.2, "72h": 0.1}
    alerts = calc.multi_window_burn_rate_alerts(burn_rates)
    assert alerts == []


def test_mwmb_fast_burn_fires_critical(calc):
    burn_rates = {"1h": 15.0, "6h": 0.5, "24h": 0.2, "72h": 0.1}
    alerts = calc.multi_window_burn_rate_alerts(burn_rates)
    names = [a["alert_name"] for a in alerts]
    assert "critical_fast_burn" in names


def test_mwmb_slow_burn_fires_warning(calc):
    burn_rates = {"1h": 1.0, "6h": 1.0, "24h": 4.0, "72h": 0.5}
    alerts = calc.multi_window_burn_rate_alerts(burn_rates)
    names = [a["alert_name"] for a in alerts]
    assert "warning_slow_burn" in names


def test_mwmb_multiple_windows_fire(calc):
    burn_rates = {"1h": 20.0, "6h": 8.0, "24h": 5.0, "72h": 2.0}
    alerts = calc.multi_window_burn_rate_alerts(burn_rates)
    assert len(alerts) == 4


# ── Test: format_error_budget_report ─────────────────────────────────────────

def test_format_report_contains_slo_name(calc, good_metrics):
    status = calc.compute_error_budget_status(good_metrics)
    report = calc.format_error_budget_report(status)
    assert "api-availability" in report


def test_format_report_contains_budget_info(calc, good_metrics):
    status = calc.compute_error_budget_status(good_metrics)
    report = calc.format_error_budget_report(status)
    assert "Budget Total" in report
    assert "Budget Remaining" in report
