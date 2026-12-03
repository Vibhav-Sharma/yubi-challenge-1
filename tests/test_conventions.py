"""Unit tests for day-count conventions, business-day rules, and zero-float AST audit."""

from __future__ import annotations

import ast
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from src.conventions.day_count import (
    DEFAULT_INDIAN_HOLIDAYS,
    add_months,
    adjust_business_day,
    year_fraction,
)
from src.models.schemas import BusinessDayConvention, DayCountConvention

KERNEL_DIRS = [
    Path("src/decimal_ctx.py"),
    Path("src/conventions"),
    Path("src/schedule"),
    Path("src/pricing"),
    Path("src/analytics"),
    Path("src/elasticity"),
]


def _iter_python_files() -> list[Path]:
    root = Path(__file__).resolve().parent.parent
    files: list[Path] = []
    for rel in KERNEL_DIRS:
        target = root / rel
        if target.is_file():
            files.append(target)
        elif target.is_dir():
            files.extend(sorted(target.rglob("*.py")))
    return files


def test_zero_float_arithmetic_in_core_kernel() -> None:
    """Prove via AST inspection that core financial modules contain zero floats or math imports."""
    for py_file in _iter_python_files():
        tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and isinstance(node.value, float):
                pytest.fail(f"Float literal {node.value!r} found in {py_file}:{node.lineno}")
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "float":
                pytest.fail(f"float() call found in {py_file}:{node.lineno}")
            if isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name == "math":
                        pytest.fail(f"import math found in {py_file}:{node.lineno}")
            if isinstance(node, ast.ImportFrom) and node.module == "math":
                pytest.fail(f"from math import found in {py_file}:{node.lineno}")


def test_act_365f_and_act_360_leap_year() -> None:
    start = date(2024, 1, 1)
    end = date(2025, 1, 1)  # 2024 is a leap year -> 366 actual days
    assert year_fraction(start, end, DayCountConvention.ACT_365F) == Decimal("366") / Decimal("365")
    assert year_fraction(start, end, DayCountConvention.ACT_360) == Decimal("366") / Decimal("360")


def test_act_act_isma_regular_and_stub() -> None:
    # Regular semi-annual period is always exactly 0.5 regardless of 181 vs 184 days
    s1, e1 = date(2024, 2, 29), date(2024, 8, 29)
    assert year_fraction(s1, e1, DayCountConvention.ACT_ACT_ISMA, s1, e1, 2) == Decimal("0.5")

    # Half-way through a 184-day semi-annual period
    s2, e2 = date(2025, 3, 1), date(2025, 9, 1)
    mid = date(2025, 6, 1)  # 92 days into 184-day period
    assert year_fraction(s2, mid, DayCountConvention.ACT_ACT_ISMA, s2, e2, 2) == Decimal("0.25")


def test_30_360_us_and_30e_360_differences() -> None:
    # 30/360 US keeps d2=31 when d1 < 30, whereas 30E/360 clamps both d1 and d2 to 30
    start = date(2025, 1, 15)
    end = date(2025, 3, 31)
    us = year_fraction(start, end, DayCountConvention.THIRTY_360_US)
    euro = year_fraction(start, end, DayCountConvention.THIRTY_E_360)
    assert us == Decimal("76") / Decimal("360")
    assert euro == Decimal("75") / Decimal("360")

    # End-of-Feb handling in 30/360 US
    feb_leap = date(2024, 2, 29)
    mar_end = date(2024, 3, 31)
    assert year_fraction(feb_leap, mar_end, DayCountConvention.THIRTY_360_US) == Decimal("30") / Decimal("360")


def test_business_day_adjustments_and_indian_holidays() -> None:
    # 2026-01-26 is Monday, Republic Day (Indian holiday)
    rep_day = date(2026, 1, 26)
    assert rep_day in DEFAULT_INDIAN_HOLIDAYS
    assert adjust_business_day(rep_day, BusinessDayConvention.UNADJUSTED) == rep_day
    assert adjust_business_day(rep_day, BusinessDayConvention.FOLLOWING) == date(2026, 1, 27)
    assert adjust_business_day(rep_day, BusinessDayConvention.PRECEDING) == date(2026, 1, 23)

    # Modified following crosses month end: 2026-10-31 is Saturday -> Following is Nov 2 -> rolls back to Oct 30
    month_end_sat = date(2026, 10, 31)
    assert adjust_business_day(month_end_sat, BusinessDayConvention.FOLLOWING) == date(2026, 11, 2)
    assert adjust_business_day(month_end_sat, BusinessDayConvention.MODIFIED_FOLLOWING) == date(2026, 10, 30)


def test_add_months_eom_anchor_preservation() -> None:
    d = date(2025, 8, 31)
    feb = add_months(d, -6, anchor_day=31)
    assert feb == date(2025, 2, 28)
    back_to_aug = add_months(feb, 6, anchor_day=31)
    assert back_to_aug == date(2025, 8, 31)

