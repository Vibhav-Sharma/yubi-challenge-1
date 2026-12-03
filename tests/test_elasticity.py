"""Unit tests for the Price Elasticity of Demand and Dutch Auction Clearing Engine."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from src.elasticity.demand import clear_auction
from src.models.schemas import (
    BondTermSheet,
    CouponFrequency,
    DayCountConvention,
    DemandCurveInput,
    OrderBookBid,
)


def test_constant_elasticity_exact_clearing() -> None:
    # Q(P) = 100000 * P^(-2), issue_size = 10 -> P* = sqrt(10000) = 100
    inp = DemandCurveInput(
        issue_size=Decimal("10"),
        model_type="constant_elasticity",
        scale_a=Decimal("100000"),
        elasticity_ed=Decimal("-2"),
        min_price=Decimal("50"),
        max_price=Decimal("150"),
        bond_term_sheet=BondTermSheet(
            bond_id="ELAS-BOND",
            face_value=Decimal("100"),
            coupon_rate=Decimal("0.07"),
            coupon_frequency=CouponFrequency.SEMI_ANNUAL,
            issue_date=date(2026, 1, 1),
            maturity_date=date(2031, 1, 1),
            settlement_date=date(2026, 1, 1),
            day_count_convention=DayCountConvention.ACT_ACT_ISMA,
        ),
    )
    res = clear_auction(inp)
    assert abs(res.clearing_price - Decimal("100")) < Decimal("1e-20")
    assert res.clearing_yield is not None
    assert abs(res.clearing_yield - Decimal("0.07")) < Decimal("1e-15")
    assert res.point_price_elasticity == Decimal("-2")
    assert res.cleared_volume <= inp.issue_size
    assert len(res.shock_impacts) == 4


def test_order_book_clearing_oversubscribed_and_undersubscribed() -> None:
    bids = [
        OrderBookBid(bidder_id="B1", price=Decimal("102"), quantity=Decimal("300")),
        OrderBookBid(bidder_id="B2", price=Decimal("100"), quantity=Decimal("400")),
        OrderBookBid(bidder_id="B3", price=Decimal("98"), quantity=Decimal("500")),
    ]
    # Issue size = 500 -> clears halfway between (102, 300) and (100, 700) -> P* = 101
    res_mid = clear_auction(
        DemandCurveInput(issue_size=Decimal("500"), model_type="order_book", bids=bids)
    )
    assert abs(res_mid.clearing_price - Decimal("101")) < Decimal("1e-18")
    assert res_mid.cleared_volume == Decimal("500")
    assert res_mid.oversubscription_ratio == Decimal("1200") / Decimal("500")
    assert res_mid.point_price_elasticity < Decimal("0")

    # Undersubscribed issue size = 2000 -> clears at bottom price 98 with cleared_volume = 1200
    res_under = clear_auction(
        DemandCurveInput(issue_size=Decimal("2000"), model_type="order_book", bids=bids)
    )
    assert res_under.clearing_price == Decimal("98")
    assert res_under.cleared_volume == Decimal("1200")
    assert res_under.cleared_volume <= Decimal("2000")

