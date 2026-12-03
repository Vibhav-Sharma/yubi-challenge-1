"""Fixed-income risk analytics and zero-curve bootstrapping."""

from src.analytics.risk import (
    ZeroCurve,
    bootstrap_zero_curve,
    brent_solve,
    cash_flow_period_times,
    cash_flow_year_times,
    compute_risk_metrics,
    discount_cash_flows_curve,
    discount_cash_flows_flat,
    safeguarded_newton_brent,
)

__all__ = [
    "ZeroCurve",
    "bootstrap_zero_curve",
    "brent_solve",
    "cash_flow_period_times",
    "cash_flow_year_times",
    "compute_risk_metrics",
    "discount_cash_flows_curve",
    "discount_cash_flows_flat",
    "safeguarded_newton_brent",
]

