"""Unit tests for duration, convexity, DV01/PV01, and callable effective duration."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from src.models.schemas import (
    BondTermSheet,
    BondType,
    CouponFrequency,
    DayCountConvention,
    MarketData,
    OptionScheduleItem,
    YieldCurvePoint,
)
from src.pricing.engine import price_bond


def test_zero_coupon_macaulay_duration_equals_maturity_years() -> None:
    bond = BondTermSheet(
        bond_id="ZCB-5Y",
        bond_type=BondType.ZERO_COUPON,
        face_value=Decimal("100"),
        coupon_rate=Decimal("0"),
        coupon_frequency=CouponFrequency.ZERO_COUPON,
        issue_date=date(2025, 1, 1),
        maturity_date=date(2030, 1, 1),
        settlement_date=date(2025, 1, 1),
        day_count_convention=DayCountConvention.THIRTY_E_360,
    )
    res = price_bond(bond, MarketData(valuation_date=date(2025, 1, 1), flat_yield=Decimal("0.08")))
    assert res.macaulay_duration == Decimal("5")
    assert abs(res.modified_duration - Decimal("5") / Decimal("1.04")) < Decimal("1e-24")
    assert res.convexity > Decimal("0")
    assert res.dv01 > Decimal("0")
    assert res.effective_duration is None


def test_callable_effective_duration_compression() -> None:
    common = dict(
        face_value=Decimal("100"),
        coupon_rate=Decimal("0.09"),
        coupon_frequency=CouponFrequency.SEMI_ANNUAL,
        issue_date=date(2024, 6, 15),
        maturity_date=date(2034, 6, 15),
        settlement_date=date(2026, 6, 15),
        day_count_convention=DayCountConvention.ACT_ACT_ISMA,
    )
    non_callable = BondTermSheet(bond_id="NC-10Y", bond_type=BondType.FIXED, **common)
    callable_bond = BondTermSheet(
        bond_id="C-10Y",
        bond_type=BondType.CALLABLE,
        call_schedule=[OptionScheduleItem(option_date=date(2028, 6, 15), strike_price=Decimal("100"))],
        **common,
    )
    # Low market yield -> call is deep in the money, so effective duration compresses toward 2Y
    mkt = MarketData(valuation_date=date(2026, 6, 15), flat_yield=Decimal("0.05"))
    res_nc = price_bond(non_callable, mkt)
    res_c = price_bond(callable_bond, mkt)
    assert res_c.effective_duration is not None
    assert res_c.effective_duration < res_nc.modified_duration


def test_curve_pv01_positive_for_long_bond() -> None:
    bond = BondTermSheet(
        bond_id="CURVE-RISK",
        face_value=Decimal("100"),
        coupon_rate=Decimal("0.07"),
        coupon_frequency=CouponFrequency.SEMI_ANNUAL,
        issue_date=date(2026, 6, 15),
        maturity_date=date(2031, 6, 15),
        settlement_date=date(2026, 6, 15),
        day_count_convention=DayCountConvention.ACT_ACT_ISMA,
    )
    mkt = MarketData(
        valuation_date=date(2026, 6, 15),
        yield_curve=[
            YieldCurvePoint(tenor_years=Decimal("1"), par_yield=Decimal("0.065")),
            YieldCurvePoint(tenor_years=Decimal("3"), par_yield=Decimal("0.068")),
            YieldCurvePoint(tenor_years=Decimal("5"), par_yield=Decimal("0.070")),
        ],
    )
    res = price_bond(bond, mkt)
    assert res.pv01 > Decimal("0")
    assert res.dv01 > Decimal("0")


def test_puttable_effective_duration_compression() -> None:
    common = dict(
        face_value=Decimal("100"),
        coupon_rate=Decimal("0.06"),
        coupon_frequency=CouponFrequency.SEMI_ANNUAL,
        issue_date=date(2024, 6, 15),
        maturity_date=date(2034, 6, 15),
        settlement_date=date(2026, 6, 15),
        day_count_convention=DayCountConvention.ACT_ACT_ISMA,
    )
    non_puttable = BondTermSheet(bond_id="NP-10Y", bond_type=BondType.FIXED, **common)
    puttable_bond = BondTermSheet(
        bond_id="P-10Y",
        bond_type=BondType.PUTTABLE,
        put_schedule=[OptionScheduleItem(option_date=date(2028, 6, 15), strike_price=Decimal("100"))],
        **common,
    )
    # High yield -> put is deep in the money, compressing effective duration toward 2Y
    mkt = MarketData(valuation_date=date(2026, 6, 15), flat_yield=Decimal("0.11"))
    res_np = price_bond(non_puttable, mkt)
    res_p = price_bond(puttable_bond, mkt)
    assert res_p.effective_duration is not None
    assert res_p.effective_duration < res_np.modified_duration

