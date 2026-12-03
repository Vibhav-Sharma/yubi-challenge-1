"""Cash-flow schedule generation for fixed, zero-coupon, step-up, amortizing, and option-embedded bonds."""

from __future__ import annotations

from src.schedule.cashflow import (
    accrued_interest_for_date,
    build_exercise_cash_flows,
    generate_cash_flows,
)

__all__ = [
    "accrued_interest_for_date",
    "build_exercise_cash_flows",
    "generate_cash_flows",
]

