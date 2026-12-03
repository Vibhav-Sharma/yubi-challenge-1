"""Unit and edge-case tests for the high-precision pricing and solver engine."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from src.analytics.risk import bootstrap_zero_curve, discount_cash_flows_curve
from src.models.schemas import (
    BondTermSheet,
    BondType,
    BusinessDayConvention,
    CouponFrequency,
    DayCountConvention,
    MarketData,
    OptionScheduleItem,
    YieldCurvePoint,
)
from src.pricing.engine import price_bond, price_from_yield
from src.schedule.cashflow import generate_cash_flows


def test_settlement_on_coupon_date_and_par_bond() -> None:
    bond = BondTermSheet(
        bond_id="PAR-COUPON",
        face_value=Decimal("100"),
        coupon_rate=Decimal("0.075"),
        coupon_frequency=CouponFrequency.SEMI_ANNUAL,
        issue_date=date(2024, 6, 15),
        maturity_date=date(2034, 6, 15),
        settlement_date=date(2026, 6, 15),
        day_count_convention=DayCountConvention.ACT_ACT_ISMA,
    )
    mkt = MarketData(valuation_date=date(2026, 6, 15), flat_yield=Decimal("0.075"))
    res = price_bond(bond, mkt)
    assert res.accrued_interest == Decimal("0")
    assert abs(res.clean_price - Decimal("100")) < Decimal("1e-20")
    assert res.dirty_price == res.clean_price


def test_one_day_to_maturity_and_extreme_distressed_yield() -> None:
    bond = BondTermSheet(
        bond_id="1DTM",
        bond_type=BondType.ZERO_COUPON,
        face_value=Decimal("100"),
        coupon_rate=Decimal("0"),
        coupon_frequency=CouponFrequency.ZERO_COUPON,
        issue_date=date(2025, 6, 15),
        maturity_date=date(2026, 6, 15),
        settlement_date=date(2026, 6, 14),
        day_count_convention=DayCountConvention.ACT_365F,
    )
    mkt_price = MarketData(valuation_date=date(2026, 6, 14), market_clean_price=Decimal("99.50"))
    res = price_bond(bond, mkt_price)
    assert res.ytm is not None and res.ytm > Decimal("1.0")
    clean_rt, _, _ = price_from_yield(bond, res.ytm)
    assert abs(clean_rt - Decimal("99.50")) < Decimal("1e-12")

    # 500% yield distressed bond round-trip
    distressed = BondTermSheet(
        bond_id="DISTRESSED-500",
        face_value=Decimal("100"),
        coupon_rate=Decimal("0.05"),
        coupon_frequency=CouponFrequency.SEMI_ANNUAL,
        issue_date=date(2025, 1, 15),
        maturity_date=date(2030, 1, 15),
        settlement_date=date(2026, 1, 15),
        day_count_convention=DayCountConvention.ACT_ACT_ISMA,
    )
    c500, _, _ = price_from_yield(distressed, Decimal("5.00"))
    solved = price_bond(
        distressed, MarketData(valuation_date=date(2026, 1, 15), market_clean_price=c500)
    )
    assert solved.ytm is not None
    assert abs(solved.ytm - Decimal("5.00")) < Decimal("1e-15")


def test_negative_yield_pricing_and_solving() -> None:
    bond = BondTermSheet(
        bond_id="NEG-YLD",
        face_value=Decimal("100"),
        coupon_rate=Decimal("0.01"),
        coupon_frequency=CouponFrequency.ANNUAL,
        issue_date=date(2025, 3, 1),
        maturity_date=date(2030, 3, 1),
        settlement_date=date(2026, 3, 1),
        day_count_convention=DayCountConvention.ACT_ACT_ISMA,
    )
    neg_y = Decimal("-0.035")
    clean_px, dirty_px, _ = price_from_yield(bond, neg_y)
    assert clean_px > Decimal("100")

    res = price_bond(bond, MarketData(valuation_date=date(2026, 3, 1), market_clean_price=clean_px))
    assert res.ytm is not None
    assert abs(res.ytm - neg_y) < Decimal("1e-15")
    assert res.dirty_price == dirty_px


def test_leap_year_feb_29_bond() -> None:
    bond = BondTermSheet(
        bond_id="LEAP-29",
        face_value=Decimal("100"),
        coupon_rate=Decimal("0.06"),
        coupon_frequency=CouponFrequency.ANNUAL,
        issue_date=date(2024, 2, 29),
        maturity_date=date(2028, 2, 29),
        settlement_date=date(2025, 2, 28),
        day_count_convention=DayCountConvention.ACT_ACT_ISMA,
        business_day_convention=BusinessDayConvention.UNADJUSTED,
    )
    res = price_bond(bond, MarketData(valuation_date=date(2025, 2, 28), flat_yield=Decimal("0.06")))
    assert res.accrued_interest == Decimal("0")
    assert abs(res.clean_price - Decimal("100")) < Decimal("1e-20")


def test_callable_ytc_and_ytw_le_ytm() -> None:
    bond = BondTermSheet(
        bond_id="CALLABLE-YTW",
        bond_type=BondType.CALLABLE,
        face_value=Decimal("100"),
        coupon_rate=Decimal("0.09"),
        coupon_frequency=CouponFrequency.SEMI_ANNUAL,
        issue_date=date(2024, 6, 15),
        maturity_date=date(2032, 6, 15),
        settlement_date=date(2026, 6, 15),
        day_count_convention=DayCountConvention.ACT_ACT_ISMA,
        call_schedule=[
            OptionScheduleItem(option_date=date(2028, 6, 15), strike_price=Decimal("101")),
            OptionScheduleItem(option_date=date(2030, 6, 15), strike_price=Decimal("100")),
        ],
    )
    res = price_bond(bond, MarketData(valuation_date=date(2026, 6, 15), market_clean_price=Decimal("108")))
    assert res.ytm is not None
    assert res.ytc is not None
    assert res.ytw is not None
    assert res.ytw <= res.ytm
    assert res.ytw == min(res.ytm, res.ytc)


def test_zero_curve_bootstrapping_reprices_par_bonds_exactly() -> None:
    points = [
        YieldCurvePoint(tenor_years=Decimal("0.5"), par_yield=Decimal("0.060"), frequency=CouponFrequency.SEMI_ANNUAL),
        YieldCurvePoint(tenor_years=Decimal("1.0"), par_yield=Decimal("0.065"), frequency=CouponFrequency.SEMI_ANNUAL),
        YieldCurvePoint(tenor_years=Decimal("2.0"), par_yield=Decimal("0.070"), frequency=CouponFrequency.SEMI_ANNUAL),
        YieldCurvePoint(tenor_years=Decimal("5.0"), par_yield=Decimal("0.075"), frequency=CouponFrequency.SEMI_ANNUAL),
    ]
    curve = bootstrap_zero_curve(points)
    # Verify 2Y par bond reprices to 100 on the bootstrapped curve
    par_2y = BondTermSheet(
        bond_id="PAR-2Y",
        face_value=Decimal("100"),
        coupon_rate=Decimal("0.070"),
        coupon_frequency=CouponFrequency.SEMI_ANNUAL,
        issue_date=date(2026, 6, 15),
        maturity_date=date(2028, 6, 15),
        settlement_date=date(2026, 6, 15),
        day_count_convention=DayCountConvention.ACT_ACT_ISMA,
    )
    cfs = generate_cash_flows(par_2y)
    pv = discount_cash_flows_curve(par_2y, cfs, date(2026, 6, 15), curve)
    assert abs(pv - Decimal("100")) < Decimal("1e-18")

