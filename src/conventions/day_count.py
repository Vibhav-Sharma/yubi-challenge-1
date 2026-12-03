"""Exact day-count fraction calculators and business-day roll rules.

Pure integer + Decimal arithmetic (prec=28, ROUND_HALF_EVEN). Zero float usage.
"""

from __future__ import annotations

import calendar
from datetime import date, timedelta
from decimal import Decimal
from typing import AbstractSet, Iterable

from src.decimal_ctx import (
    DAYS_360,
    DAYS_365,
    ONE,
    ZERO,
    decimal_context,
)
from src.models.schemas import BusinessDayConvention, DayCountConvention

# Representative RBI / NSE / Indian Fixed-Income Market Holidays (fixed + major movable dates)
DEFAULT_INDIAN_HOLIDAYS: frozenset[date] = frozenset(
    {
        # 2024
        date(2024, 1, 26),
        date(2024, 3, 8),
        date(2024, 3, 25),
        date(2024, 3, 29),
        date(2024, 4, 11),
        date(2024, 4, 17),
        date(2024, 5, 1),
        date(2024, 6, 17),
        date(2024, 7, 17),
        date(2024, 8, 15),
        date(2024, 10, 2),
        date(2024, 11, 1),
        date(2024, 11, 15),
        date(2024, 12, 25),
        # 2025
        date(2025, 1, 26),
        date(2025, 2, 26),
        date(2025, 3, 14),
        date(2025, 3, 31),
        date(2025, 4, 10),
        date(2025, 4, 14),
        date(2025, 4, 18),
        date(2025, 5, 1),
        date(2025, 8, 15),
        date(2025, 8, 27),
        date(2025, 10, 2),
        date(2025, 10, 21),
        date(2025, 10, 22),
        date(2025, 11, 5),
        date(2025, 12, 25),
        # 2026
        date(2026, 1, 26),
        date(2026, 3, 4),
        date(2026, 3, 20),
        date(2026, 3, 26),
        date(2026, 4, 3),
        date(2026, 4, 14),
        date(2026, 5, 1),
        date(2026, 5, 27),
        date(2026, 6, 26),
        date(2026, 8, 15),
        date(2026, 10, 2),
        date(2026, 10, 20),
        date(2026, 11, 8),
        date(2026, 11, 24),
        date(2026, 12, 25),
        # 2027-2030 fixed national holidays
        date(2027, 1, 26),
        date(2027, 5, 1),
        date(2027, 8, 15),
        date(2027, 10, 2),
        date(2027, 12, 25),
        date(2028, 1, 26),
        date(2028, 5, 1),
        date(2028, 8, 15),
        date(2028, 10, 2),
        date(2028, 12, 25),
        date(2029, 1, 26),
        date(2029, 5, 1),
        date(2029, 8, 15),
        date(2029, 10, 2),
        date(2029, 12, 25),
        date(2030, 1, 26),
        date(2030, 5, 1),
        date(2030, 8, 15),
        date(2030, 10, 2),
        date(2030, 12, 25),
    }
)


def build_holiday_set(
    extra_holidays: Iterable[date] = (),
    use_default_indian_holidays: bool = True,
) -> frozenset[date]:
    """Construct the effective holiday calendar set."""
    if not extra_holidays:
        return DEFAULT_INDIAN_HOLIDAYS if use_default_indian_holidays else frozenset()
    base = set(DEFAULT_INDIAN_HOLIDAYS) if use_default_indian_holidays else set()
    base.update(extra_holidays)
    return frozenset(base)


def is_leap_year(year: int) -> bool:
    """Return True if year is a Gregorian leap year."""
    return calendar.isleap(year)


def last_day_of_month(year: int, month: int) -> int:
    """Return the last calendar day of (year, month)."""
    return calendar.monthrange(year, month)[1]


def add_months(d: date, months: int, anchor_day: int | None = None) -> date:
    """Shift date by `months` (positive or negative), preserving anchor day / EOM."""
    target_day = anchor_day if anchor_day is not None else d.day
    total_months = (d.year * 12 + (d.month - 1)) + months
    new_year, zero_based_month = divmod(total_months, 12)
    new_month = zero_based_month + 1
    max_day = last_day_of_month(new_year, new_month)
    return date(new_year, new_month, min(target_day, max_day))


def is_weekend(d: date) -> bool:
    """Return True if date falls on Saturday or Sunday."""
    return d.weekday() >= 5


def is_business_day(d: date, holidays: AbstractSet[date] = DEFAULT_INDIAN_HOLIDAYS) -> bool:
    """Return True if date is neither a weekend nor a market holiday."""
    return not is_weekend(d) and d not in holidays


def adjust_business_day(
    d: date,
    convention: BusinessDayConvention,
    holidays: AbstractSet[date] = DEFAULT_INDIAN_HOLIDAYS,
) -> date:
    """Roll date according to the specified business-day convention."""
    if convention == BusinessDayConvention.UNADJUSTED:
        return d

    if convention == BusinessDayConvention.FOLLOWING:
        cur = d
        while not is_business_day(cur, holidays):
            cur += timedelta(days=1)
        return cur

    if convention == BusinessDayConvention.PRECEDING:
        cur = d
        while not is_business_day(cur, holidays):
            cur -= timedelta(days=1)
        return cur

    if convention == BusinessDayConvention.MODIFIED_FOLLOWING:
        cur = d
        while not is_business_day(cur, holidays):
            cur += timedelta(days=1)
        if cur.month != d.month or cur.year != d.year:
            cur = d
            while not is_business_day(cur, holidays):
                cur -= timedelta(days=1)
        return cur

    raise ValueError(f"Unsupported business-day convention: {convention}")


def _act_act_isma(
    start: date,
    end: date,
    ref_start: date | None,
    ref_end: date | None,
    frequency: int,
) -> Decimal:
    """Compute ACT/ACT (ISMA / ICMA Rule 251) year fraction."""
    effective_freq = frequency if frequency > 0 else 1
    months_per_period = 12 // effective_freq

    # Fast exact path for a single regular reference period
    if (
        ref_start is not None
        and ref_end is not None
        and ref_end > ref_start
        and start >= ref_start
        and end <= ref_end
    ):
        period_days = (ref_end - ref_start).days
        # Check if [ref_start, ref_end] is at most 1 regular period (+ small EOM/roll slack)
        expected_end = add_months(ref_start, months_per_period, ref_start.day)
        expected_start = add_months(ref_end, -months_per_period, ref_end.day)
        if abs((ref_end - expected_end).days) <= 5 or abs((expected_start - ref_start).days) <= 5:
            return Decimal((end - start).days) / (Decimal(effective_freq) * Decimal(period_days))

    # General notional-period splitting for stubs and multi-period intervals
    anchor_end = ref_end if ref_end is not None else end
    anchor_day = anchor_end.day

    # Determine whether to step backward from anchor_end or forward from ref_start
    if ref_start is not None and ref_end is not None and end > ref_end:
        # Long last stub: step forward from ref_start
        cur_start = ref_start
        anchor_day = ref_start.day
        total = ZERO
        k = 1
        while cur_start < end:
            cur_end = add_months(ref_start, k * months_per_period, anchor_day)
            if cur_end > start:
                ov_start = max(start, cur_start)
                ov_end = min(end, cur_end)
                if ov_end > ov_start:
                    p_days = (cur_end - cur_start).days
                    total += Decimal((ov_end - ov_start).days) / (
                        Decimal(effective_freq) * Decimal(p_days)
                    )
            cur_start = cur_end
            k += 1
        return total

    # Default / short-first / long-first stub: step backward from anchor_end
    cur_end = anchor_end
    total = ZERO
    k = 1
    while cur_end > start:
        cur_start = add_months(anchor_end, -k * months_per_period, anchor_day)
        if cur_start < end:
            ov_start = max(start, cur_start)
            ov_end = min(end, cur_end)
            if ov_end > ov_start:
                p_days = (cur_end - cur_start).days
                total += Decimal((ov_end - ov_start).days) / (
                    Decimal(effective_freq) * Decimal(p_days)
                )
        cur_end = cur_start
        k += 1
    return total


def year_fraction(
    start: date,
    end: date,
    convention: DayCountConvention,
    ref_start: date | None = None,
    ref_end: date | None = None,
    frequency: int = 2,
) -> Decimal:
    """Calculate the exact day-count fraction between `start` and `end`."""
    if end < start:
        raise ValueError(f"end ({end}) cannot precede start ({start}).")
    if start == end:
        return ZERO

    with decimal_context():
        if convention == DayCountConvention.ACT_365F:
            return Decimal((end - start).days) / DAYS_365

        if convention == DayCountConvention.ACT_360:
            return Decimal((end - start).days) / DAYS_360

        if convention == DayCountConvention.THIRTY_360_US:
            y1, m1, d1 = start.year, start.month, start.day
            y2, m2, d2 = end.year, end.month, end.day

            start_eom_feb = m1 == 2 and d1 == last_day_of_month(y1, 2)
            end_eom_feb = m2 == 2 and d2 == last_day_of_month(y2, 2)

            if start_eom_feb and end_eom_feb:
                d2 = 30
            if start_eom_feb:
                d1 = 30
            if d2 == 31 and d1 >= 30:
                d2 = 30
            if d1 == 31:
                d1 = 30

            numerator = 360 * (y2 - y1) + 30 * (m2 - m1) + (d2 - d1)
            return Decimal(numerator) / DAYS_360

        if convention == DayCountConvention.THIRTY_E_360:
            y1, m1, d1 = start.year, start.month, min(start.day, 30)
            y2, m2, d2 = end.year, end.month, min(end.day, 30)
            numerator = 360 * (y2 - y1) + 30 * (m2 - m1) + (d2 - d1)
            return Decimal(numerator) / DAYS_360

        if convention == DayCountConvention.ACT_ACT_ISMA:
            return _act_act_isma(start, end, ref_start, ref_end, frequency)

    raise ValueError(f"Unsupported day-count convention: {convention}")

