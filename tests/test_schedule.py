"""Unit tests for cash-flow schedule generation across bond archetypes and stubs."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from src.models.schemas import (
    AmortizationStep,
    BondTermSheet,
    BondType,
    BusinessDayConvention,
    CouponFrequency,
    DayCountConvention,
    OptionScheduleItem,
    StepCouponRule,
    StubType,
)
from src.schedule.cashflow import (
    accrued_interest_for_date,
    build_exercise_cash_flows,
    generate_cash_flows,
)


def test_frequencies_and_zero_coupon_schedule() -> None:
    for freq, expected_count in [
        (CouponFrequency.ANNUAL, 2),
        (CouponFrequency.SEMI_ANNUAL, 4),
        (CouponFrequency.QUARTERLY, 8),
        (CouponFrequency.MONTHLY, 24),
        (CouponFrequency.ZERO_COUPON, 1),
    ]:
        bond = BondTermSheet(
            bond_id=f"TEST-{freq.value}",
            bond_type=BondType.ZERO_COUPON if freq == CouponFrequency.ZERO_COUPON else BondType.FIXED,
            face_value=Decimal("100"),
            coupon_rate=Decimal("0") if freq == CouponFrequency.ZERO_COUPON else Decimal("0.08"),
            coupon_frequency=freq,
            issue_date=date(2025, 1, 15),
            maturity_date=date(2027, 1, 15),
            settlement_date=date(2025, 1, 15),
            day_count_convention=DayCountConvention.ACT_ACT_ISMA,
            business_day_convention=BusinessDayConvention.UNADJUSTED,
            stub_type=StubType.NONE,
        )
        cfs = generate_cash_flows(bond)
        assert len(cfs) == expected_count
        assert sum(cf.principal_amount for cf in cfs) == Decimal("100")


def test_short_and_long_stubs() -> None:
    # 2025-01-15 to 2026-10-15 semi-annual: regular backward dates are 2026-10-15, 2026-04-15, 2025-10-15, 2025-04-15
    base_kwargs = dict(
        bond_id="STUB-TEST",
        face_value=Decimal("100"),
        coupon_rate=Decimal("0.06"),
        coupon_frequency=CouponFrequency.SEMI_ANNUAL,
        issue_date=date(2025, 1, 15),
        maturity_date=date(2026, 10, 15),
        settlement_date=date(2025, 1, 15),
        day_count_convention=DayCountConvention.ACT_ACT_ISMA,
        business_day_convention=BusinessDayConvention.UNADJUSTED,
    )
    short_first = generate_cash_flows(BondTermSheet(**base_kwargs, stub_type=StubType.SHORT_FIRST))
    assert len(short_first) == 4
    assert short_first[0].is_stub is True
    assert short_first[0].accrual_start == date(2025, 1, 15)
    assert short_first[0].accrual_end == date(2025, 4, 15)

    long_first = generate_cash_flows(BondTermSheet(**base_kwargs, stub_type=StubType.LONG_FIRST))
    assert len(long_first) == 3
    assert long_first[0].is_stub is True
    assert long_first[0].accrual_start == date(2025, 1, 15)
    assert long_first[0].accrual_end == date(2025, 10, 15)

    short_last = generate_cash_flows(BondTermSheet(**base_kwargs, stub_type=StubType.SHORT_LAST))
    assert len(short_last) == 4
    assert short_last[-1].is_stub is True
    assert short_last[-1].accrual_start == date(2026, 7, 15)
    assert short_last[-1].accrual_end == date(2026, 10, 15)

    long_last = generate_cash_flows(BondTermSheet(**base_kwargs, stub_type=StubType.LONG_LAST))
    assert len(long_last) == 3
    assert long_last[-1].is_stub is True
    assert long_last[-1].accrual_start == date(2026, 1, 15)
    assert long_last[-1].accrual_end == date(2026, 10, 15)


def test_step_up_and_mid_period_step_schedule() -> None:
    bond = BondTermSheet(
        bond_id="STEP-MID",
        bond_type=BondType.STEP_UP,
        face_value=Decimal("100"),
        coupon_rate=Decimal("0.06"),
        coupon_frequency=CouponFrequency.ANNUAL,
        issue_date=date(2025, 1, 1),
        maturity_date=date(2027, 1, 1),
        settlement_date=date(2025, 1, 1),
        day_count_convention=DayCountConvention.THIRTY_E_360,
        business_day_convention=BusinessDayConvention.UNADJUSTED,
        step_schedule=[
            StepCouponRule(effective_date=date(2025, 7, 1), coupon_rate=Decimal("0.08")),
        ],
    )
    cfs = generate_cash_flows(bond)
    # Year 1: 6 months at 6% + 6 months at 8% = 3 + 4 = 7
    assert cfs[0].coupon_amount == Decimal("7")
    # Year 2: full year at 8%
    assert cfs[1].coupon_amount == Decimal("8")


def test_amortizing_schedule_reduces_interest_base() -> None:
    bond = BondTermSheet(
        bond_id="AMORT-1",
        bond_type=BondType.AMORTIZING,
        face_value=Decimal("100"),
        coupon_rate=Decimal("0.10"),
        coupon_frequency=CouponFrequency.ANNUAL,
        issue_date=date(2025, 1, 1),
        maturity_date=date(2027, 1, 1),
        settlement_date=date(2025, 1, 1),
        day_count_convention=DayCountConvention.THIRTY_E_360,
        business_day_convention=BusinessDayConvention.UNADJUSTED,
        amortization_schedule=[
            AmortizationStep(payment_date=date(2026, 1, 1), principal_pct=Decimal("0.50")),
            AmortizationStep(payment_date=date(2027, 1, 1), principal_pct=Decimal("0.50")),
        ],
    )
    cfs = generate_cash_flows(bond)
    assert cfs[0].coupon_amount == Decimal("10")
    assert cfs[0].principal_amount == Decimal("50")
    assert cfs[0].remaining_principal == Decimal("50")
    assert cfs[1].coupon_amount == Decimal("5")
    assert cfs[1].principal_amount == Decimal("50")
    assert cfs[1].remaining_principal == Decimal("0")


def test_accrued_interest_and_off_coupon_call_truncation() -> None:
    bond = BondTermSheet(
        bond_id="CALL-1",
        bond_type=BondType.CALLABLE,
        face_value=Decimal("100"),
        coupon_rate=Decimal("0.08"),
        coupon_frequency=CouponFrequency.SEMI_ANNUAL,
        issue_date=date(2025, 1, 1),
        maturity_date=date(2028, 1, 1),
        settlement_date=date(2025, 7, 1),
        day_count_convention=DayCountConvention.THIRTY_E_360,
        business_day_convention=BusinessDayConvention.UNADJUSTED,
        call_schedule=[OptionScheduleItem(option_date=date(2026, 4, 1), strike_price=Decimal("102"))],
    )
    # Exact coupon date -> 0 accrued
    assert accrued_interest_for_date(bond, date(2025, 7, 1)) == Decimal("0")
    # Half-way into semi-annual period (3 months = 2.00 accrued)
    assert accrued_interest_for_date(bond, date(2025, 10, 1)) == Decimal("2")

    ex_cfs = build_exercise_cash_flows(bond, bond.call_schedule[0])
    assert ex_cfs[-1].accrual_end == date(2026, 4, 1)
    assert ex_cfs[-1].principal_amount == Decimal("102")
    assert ex_cfs[-1].coupon_amount == Decimal("2")

