"""Deterministic cash-flow schedule generator in pure Decimal arithmetic."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import AbstractSet

from src.conventions.day_count import (
    DEFAULT_INDIAN_HOLIDAYS,
    add_months,
    adjust_business_day,
    year_fraction,
)
from src.decimal_ctx import ONE, ZERO, decimal_context
from src.models.schemas import (
    BondTermSheet,
    CashFlow,
    CouponFrequency,
    OptionScheduleItem,
    StubType,
)


def _active_coupon_rate(bond: BondTermSheet, as_of: date) -> Decimal:
    """Return the active contractual coupon rate as of `as_of`."""
    rate = bond.coupon_rate
    for step in bond.step_schedule:
        if step.effective_date <= as_of:
            rate = step.coupon_rate
        else:
            break
    return rate


def _build_accrual_boundaries(bond: BondTermSheet) -> tuple[list[date], bool, bool]:
    """Generate unadjusted accrual boundary dates and stub flags (first_stub, last_stub)."""
    issue = bond.issue_date
    maturity = bond.maturity_date
    freq = bond.coupon_frequency
    months = freq.months_per_period
    stub = bond.stub_type

    if freq == CouponFrequency.ZERO_COUPON:
        return [issue, maturity], False, False

    if stub in (StubType.SHORT_LAST, StubType.LONG_LAST):
        anchor_day = issue.day
        dates = [issue]
        k = 1
        while True:
            nxt = add_months(issue, k * months, anchor_day)
            if nxt >= maturity:
                break
            dates.append(nxt)
            k += 1

        if nxt == maturity:
            dates.append(maturity)
            return dates, False, False

        if stub == StubType.LONG_LAST and len(dates) >= 2:
            dates[-1] = maturity
        else:
            dates.append(maturity)
        return dates, False, True

    # Backward generation from maturity_date (NONE, AUTO, SHORT_FIRST, LONG_FIRST)
    anchor_day = maturity.day
    rev_dates = [maturity]
    k = 1
    while True:
        prev = add_months(maturity, -k * months, anchor_day)
        if prev <= issue:
            break
        rev_dates.append(prev)
        k += 1

    if prev == issue:
        rev_dates.append(issue)
        rev_dates.reverse()
        return rev_dates, False, False

    if stub == StubType.NONE:
        raise ValueError(
            f"Issue date {issue} and maturity date {maturity} do not align on {freq.value} "
            "boundaries with stub_type=NONE."
        )

    if stub == StubType.LONG_FIRST and len(rev_dates) >= 2:
        # Merge [issue, first_regular] with [first_regular, second_regular]
        rev_dates[-1] = issue
        rev_dates.reverse()
        return rev_dates, True, False

    # AUTO or SHORT_FIRST
    rev_dates.append(issue)
    rev_dates.reverse()
    return rev_dates, True, False


def _period_coupon_amount(
    bond: BondTermSheet,
    accrual_start: date,
    accrual_end: date,
    principal_before: Decimal,
    amort_events: list[tuple[date, Decimal]],
    ref_start: date,
    ref_end: date,
) -> tuple[Decimal, Decimal, Decimal]:
    """Compute (coupon_amount, principal_paid, dcf_total) for [accrual_start, accrual_end].

    Handles mid-period step-up coupon changes and mid-period principal amortizations.
    """
    freq_int = bond.coupon_frequency.periods_per_year
    split_points: set[date] = {accrual_start, accrual_end}

    for step in bond.step_schedule:
        if accrual_start < step.effective_date < accrual_end:
            split_points.add(step.effective_date)
    for ev_date, _ in amort_events:
        if accrual_start < ev_date < accrual_end:
            split_points.add(ev_date)

    ordered = sorted(split_points)
    cur_principal = principal_before
    coupon_amt = ZERO
    principal_paid = ZERO

    amort_by_date: dict[date, Decimal] = {}
    for ev_date, amt in amort_events:
        amort_by_date[ev_date] = amort_by_date.get(ev_date, ZERO) + amt

    for idx in range(len(ordered) - 1):
        sub_start = ordered[idx]
        sub_end = ordered[idx + 1]
        if idx > 0 and sub_start in amort_by_date:
            amt = min(cur_principal, amort_by_date[sub_start])
            cur_principal -= amt
            principal_paid += amt

        sub_rate = _active_coupon_rate(bond, sub_start)
        sub_dcf = year_fraction(
            sub_start,
            sub_end,
            bond.day_count_convention,
            ref_start=ref_start,
            ref_end=ref_end,
            frequency=freq_int,
        )
        coupon_amt += cur_principal * sub_rate * sub_dcf

    # Amortization occurring exactly on accrual_end
    if accrual_end in amort_by_date:
        amt = min(cur_principal, amort_by_date[accrual_end])
        cur_principal -= amt
        principal_paid += amt

    total_dcf = year_fraction(
        accrual_start,
        accrual_end,
        bond.day_count_convention,
        ref_start=ref_start,
        ref_end=ref_end,
        frequency=freq_int,
    )
    return coupon_amt, principal_paid, total_dcf


def generate_cash_flows(
    bond: BondTermSheet,
    holidays: AbstractSet[date] = DEFAULT_INDIAN_HOLIDAYS,
) -> list[CashFlow]:
    """Generate the complete deterministic cash-flow schedule for `bond`."""
    with decimal_context():
        boundaries, first_stub, last_stub = _build_accrual_boundaries(bond)
        bdc = bond.business_day_convention
        freq = bond.coupon_frequency

        if freq == CouponFrequency.ZERO_COUPON:
            redemption = bond.redemption_value if bond.redemption_value is not None else bond.face_value
            dcf = year_fraction(
                bond.issue_date,
                bond.maturity_date,
                bond.day_count_convention,
                ref_start=bond.issue_date,
                ref_end=bond.maturity_date,
                frequency=1,
            )
            pay_date = adjust_business_day(bond.maturity_date, bdc, holidays)
            return [
                CashFlow(
                    accrual_start=bond.issue_date,
                    accrual_end=bond.maturity_date,
                    payment_date=pay_date,
                    coupon_rate=ZERO,
                    accrual_fraction=dcf,
                    coupon_amount=ZERO,
                    principal_amount=redemption,
                    total_amount=redemption,
                    remaining_principal=ZERO,
                    is_stub=False,
                )
            ]

        amort_events: list[tuple[date, Decimal]] = [
            (step.payment_date, bond.face_value * step.principal_pct)
            for step in bond.amortization_schedule
        ]

        remaining_principal = bond.face_value
        cash_flows: list[CashFlow] = []
        num_periods = len(boundaries) - 1

        for idx in range(num_periods):
            a_start = boundaries[idx]
            a_end = boundaries[idx + 1]
            is_stub = (idx == 0 and first_stub) or (idx == num_periods - 1 and last_stub)
            is_final = idx == num_periods - 1

            period_amorts = [
                (d, amt) for d, amt in amort_events if a_start < d <= a_end
            ]

            coupon_amt, principal_paid, dcf = _period_coupon_amount(
                bond=bond,
                accrual_start=a_start,
                accrual_end=a_end,
                principal_before=remaining_principal,
                amort_events=period_amorts,
                ref_start=a_start,
                ref_end=a_end,
            )

            remaining_principal -= principal_paid

            if is_final:
                if bond.redemption_value is not None and not bond.amortization_schedule:
                    principal_paid = bond.redemption_value
                else:
                    principal_paid += remaining_principal
                remaining_principal = ZERO

            pay_date = adjust_business_day(a_end, bdc, holidays)
            active_rate = _active_coupon_rate(bond, a_start)

            cash_flows.append(
                CashFlow(
                    accrual_start=a_start,
                    accrual_end=a_end,
                    payment_date=pay_date,
                    coupon_rate=active_rate,
                    accrual_fraction=dcf,
                    coupon_amount=coupon_amt,
                    principal_amount=principal_paid,
                    total_amount=coupon_amt + principal_paid,
                    remaining_principal=remaining_principal,
                    is_stub=is_stub,
                )
            )

        return cash_flows


def accrued_interest_for_date(
    bond: BondTermSheet,
    settlement_date: date,
    cash_flows: list[CashFlow] | None = None,
    holidays: AbstractSet[date] = DEFAULT_INDIAN_HOLIDAYS,
) -> Decimal:
    """Compute exact accrued interest as of `settlement_date`."""
    with decimal_context():
        if bond.coupon_frequency == CouponFrequency.ZERO_COUPON:
            return ZERO
        if settlement_date <= bond.issue_date or settlement_date >= bond.maturity_date:
            return ZERO

        cfs = cash_flows if cash_flows is not None else generate_cash_flows(bond, holidays)
        freq_int = bond.coupon_frequency.periods_per_year

        for cf in cfs:
            if cf.accrual_start <= settlement_date < cf.accrual_end:
                if settlement_date == cf.accrual_start:
                    return ZERO
                prior_amort = sum(
                    (
                        bond.face_value * step.principal_pct
                        for step in bond.amortization_schedule
                        if step.payment_date <= cf.accrual_start
                    ),
                    ZERO,
                )
                principal_base = bond.face_value - prior_amort
                # Account for any step-up or mid-period amortization up to settlement_date
                amort_up_to_settle = [
                    (step.payment_date, bond.face_value * step.principal_pct)
                    for step in bond.amortization_schedule
                    if cf.accrual_start < step.payment_date <= settlement_date
                ]
                accrued_amt, _, _ = _period_coupon_amount(
                    bond=bond,
                    accrual_start=cf.accrual_start,
                    accrual_end=settlement_date,
                    principal_before=principal_base,
                    amort_events=amort_up_to_settle,
                    ref_start=cf.accrual_start,
                    ref_end=cf.accrual_end,
                )
                return accrued_amt

        return ZERO


def build_exercise_cash_flows(
    bond: BondTermSheet,
    option_item: OptionScheduleItem,
    holidays: AbstractSet[date] = DEFAULT_INDIAN_HOLIDAYS,
) -> list[CashFlow]:
    """Build truncated cash flows up to an embedded call or put exercise date."""
    with decimal_context():
        base_cfs = generate_cash_flows(bond, holidays)
        ex_date = option_item.option_date

        if ex_date >= bond.maturity_date:
            # Replace final principal with strike price if exercise is at maturity
            if not base_cfs:
                return base_cfs
            last = base_cfs[-1]
            updated_last = last.model_copy(
                update={
                    "principal_amount": option_item.strike_price,
                    "total_amount": last.coupon_amount + option_item.strike_price,
                    "remaining_principal": ZERO,
                }
            )
            return [*base_cfs[:-1], updated_last]

        truncated: list[CashFlow] = []
        for cf in base_cfs:
            if cf.accrual_end < ex_date:
                truncated.append(cf)
            elif cf.accrual_end == ex_date:
                truncated.append(
                    cf.model_copy(
                        update={
                            "principal_amount": option_item.strike_price,
                            "total_amount": cf.coupon_amount + option_item.strike_price,
                            "remaining_principal": ZERO,
                        }
                    )
                )
                break
            elif cf.accrual_start < ex_date < cf.accrual_end:
                # Exercise occurs between coupon dates: accrued coupon up to ex_date + clean strike
                prior_amort = sum(
                    (
                        bond.face_value * step.principal_pct
                        for step in bond.amortization_schedule
                        if step.payment_date <= cf.accrual_start
                    ),
                    ZERO,
                )
                principal_base = bond.face_value - prior_amort
                amort_up_to_ex = [
                    (step.payment_date, bond.face_value * step.principal_pct)
                    for step in bond.amortization_schedule
                    if cf.accrual_start < step.payment_date <= ex_date
                ]
                accrued_coupon, _, dcf = _period_coupon_amount(
                    bond=bond,
                    accrual_start=cf.accrual_start,
                    accrual_end=ex_date,
                    principal_before=principal_base,
                    amort_events=amort_up_to_ex,
                    ref_start=cf.accrual_start,
                    ref_end=cf.accrual_end,
                )
                pay_date = adjust_business_day(ex_date, bond.business_day_convention, holidays)
                truncated.append(
                    CashFlow(
                        accrual_start=cf.accrual_start,
                        accrual_end=ex_date,
                        payment_date=pay_date,
                        coupon_rate=_active_coupon_rate(bond, cf.accrual_start),
                        accrual_fraction=dcf,
                        coupon_amount=accrued_coupon,
                        principal_amount=option_item.strike_price,
                        total_amount=accrued_coupon + option_item.strike_price,
                        remaining_principal=ZERO,
                        is_stub=True,
                    )
                )
                break

        return truncated
