"""Property-based mathematical invariant tests using Hypothesis."""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

from hypothesis import given, settings, strategies as st

from src.elasticity.demand import clear_auction
from src.models.schemas import (
    BondTermSheet,
    BondType,
    BusinessDayConvention,
    CouponFrequency,
    DayCountConvention,
    DemandCurveInput,
    MarketData,
    OptionScheduleItem,
    OrderBookBid,
    StubType,
)
from src.pricing.engine import price_bond, price_from_yield

PAR_COMPATIBLE_DCCS = [
    DayCountConvention.ACT_ACT_ISMA,
    DayCountConvention.THIRTY_360_US,
    DayCountConvention.THIRTY_E_360,
]

ALL_DCCS = list(DayCountConvention)
COUPON_FREQS = [
    CouponFrequency.ANNUAL,
    CouponFrequency.SEMI_ANNUAL,
    CouponFrequency.QUARTERLY,
    CouponFrequency.MONTHLY,
]


@st.composite
def random_option_free_bonds(draw: st.DrawFn) -> tuple[BondTermSheet, Decimal]:
    face = Decimal(draw(st.integers(min_value=100, max_value=10000)))
    is_zero = draw(st.booleans())
    if is_zero:
        freq = CouponFrequency.ZERO_COUPON
        bond_type = BondType.ZERO_COUPON
        coupon_rate = Decimal("0")
    else:
        freq = draw(st.sampled_from(COUPON_FREQS))
        bond_type = BondType.FIXED
        coupon_bps = draw(st.integers(min_value=50, max_value=1800))
        coupon_rate = Decimal(coupon_bps) / Decimal("10000")

    issue_year = draw(st.integers(min_value=2020, max_value=2025))
    issue_month = draw(st.integers(min_value=1, max_value=12))
    issue_day = draw(st.integers(min_value=1, max_value=28))
    issue_date = date(issue_year, issue_month, issue_day)

    tenor_years = draw(st.integers(min_value=1, max_value=15))
    maturity_date = date(issue_year + tenor_years, issue_month, issue_day)

    total_days = (maturity_date - issue_date).days
    settle_offset = draw(st.integers(min_value=0, max_value=total_days - 1))
    settlement_date = issue_date + timedelta(days=settle_offset)

    dcc = draw(st.sampled_from(ALL_DCCS))
    bdc = draw(st.sampled_from(list(BusinessDayConvention)))

    yield_bps = draw(st.integers(min_value=-1500, max_value=15000))  # -15% to +150%
    ytm = Decimal(yield_bps) / Decimal("10000")

    bond = BondTermSheet(
        bond_id="HYP-BOND",
        bond_type=bond_type,
        face_value=face,
        coupon_rate=coupon_rate,
        coupon_frequency=freq,
        issue_date=issue_date,
        maturity_date=maturity_date,
        settlement_date=settlement_date,
        day_count_convention=dcc,
        business_day_convention=bdc,
        stub_type=StubType.AUTO,
    )
    return bond, ytm


@settings(max_examples=120, deadline=None)
@given(data=random_option_free_bonds())
def test_invariant_round_trip_and_accounting_identity(
    data: tuple[BondTermSheet, Decimal],
) -> None:
    """Invariant 1 & 2: abs(price(ytm(P)) - P) < 1e-7 and dirty == clean + accrued exactly."""
    bond, ytm = data
    clean_px, dirty_px, accrued = price_from_yield(bond, ytm)

    # Invariant 2: Exact accounting identity
    assert dirty_px == clean_px + accrued

    if clean_px > Decimal("0"):
        solved = price_bond(
            bond,
            MarketData(valuation_date=bond.settlement_date, market_clean_price=clean_px),
            include_cash_flows=False,
        )
        assert solved.dirty_price == solved.clean_price + solved.accrued_interest
        assert solved.ytm is not None
        re_clean, _, _ = price_from_yield(bond, solved.ytm)
        # Invariant 1: Round-trip parity strictly tighter than 1e-7
        assert abs(re_clean - clean_px) < Decimal("1e-7")


@settings(max_examples=80, deadline=None)
@given(
    face=st.integers(min_value=100, max_value=5000),
    coupon_bps=st.integers(min_value=100, max_value=1500),
    freq=st.sampled_from(COUPON_FREQS),
    dcc=st.sampled_from(PAR_COMPATIBLE_DCCS),
    periods=st.integers(min_value=2, max_value=20),
    settle_period_idx=st.integers(min_value=0, max_value=19),
)
def test_invariant_par_bond_theorem(
    face: int,
    coupon_bps: int,
    freq: CouponFrequency,
    dcc: DayCountConvention,
    periods: int,
    settle_period_idx: int,
) -> None:
    """Invariant 3: On a coupon date with ytm == coupon_rate, clean_price == face_value."""
    from src.conventions.day_count import add_months

    months = freq.months_per_period
    issue_date = date(2024, 1, 15)
    maturity_date = add_months(issue_date, periods * months, 15)
    idx = settle_period_idx % periods
    settlement_date = add_months(issue_date, idx * months, 15)
    c_rate = Decimal(coupon_bps) / Decimal("10000")

    bond = BondTermSheet(
        bond_id="PAR-HYP",
        face_value=Decimal(face),
        coupon_rate=c_rate,
        coupon_frequency=freq,
        issue_date=issue_date,
        maturity_date=maturity_date,
        settlement_date=settlement_date,
        day_count_convention=dcc,
        business_day_convention=BusinessDayConvention.UNADJUSTED,
        stub_type=StubType.NONE,
    )
    res = price_bond(
        bond,
        MarketData(valuation_date=settlement_date, flat_yield=c_rate),
        include_cash_flows=False,
    )
    assert res.accrued_interest == Decimal("0")
    assert abs(res.clean_price - Decimal(face)) < Decimal("1e-20")


@settings(max_examples=100, deadline=None)
@given(
    data=random_option_free_bonds(),
    delta_bps=st.integers(min_value=1, max_value=1000),
)
def test_invariant_strict_monotonicity_and_positive_convexity(
    data: tuple[BondTermSheet, Decimal],
    delta_bps: int,
) -> None:
    """Invariant 4 & 5: Increasing yield strictly lowers price; convexity > 0."""
    bond, y1 = data
    dy = Decimal(delta_bps) / Decimal("10000")
    y2 = y1 + dy
    y_mid = (y1 + y2) / Decimal("2")

    c1, d1, _ = price_from_yield(bond, y1)
    c2, d2, _ = price_from_yield(bond, y2)
    _, d_mid, _ = price_from_yield(bond, y_mid)

    # Strict monotonicity
    assert d1 > d2
    assert c1 > c2

    # Positive convexity (both Jensen midpoint inequality and analytical metric)
    assert d_mid < (d1 + d2) / Decimal("2")
    res = price_bond(
        bond,
        MarketData(valuation_date=bond.settlement_date, flat_yield=y1),
        include_cash_flows=False,
    )
    assert res.convexity > Decimal("0")


@settings(max_examples=80, deadline=None)
@given(
    coupon_bps=st.integers(min_value=400, max_value=1200),
    clean_px_cents=st.integers(min_value=8500, max_value=12000),
    strike_cents=st.integers(min_value=9900, max_value=10300),
)
def test_invariant_callable_ytw_le_ytm(
    coupon_bps: int,
    clean_px_cents: int,
    strike_cents: int,
) -> None:
    """Invariant 6: Callable YTW <= YTM."""
    bond = BondTermSheet(
        bond_id="CALL-HYP",
        bond_type=BondType.CALLABLE,
        face_value=Decimal("100"),
        coupon_rate=Decimal(coupon_bps) / Decimal("10000"),
        coupon_frequency=CouponFrequency.SEMI_ANNUAL,
        issue_date=date(2024, 6, 15),
        maturity_date=date(2032, 6, 15),
        settlement_date=date(2026, 6, 15),
        day_count_convention=DayCountConvention.ACT_ACT_ISMA,
        call_schedule=[
            OptionScheduleItem(
                option_date=date(2028, 6, 15),
                strike_price=Decimal(strike_cents) / Decimal("100"),
            )
        ],
    )
    res = price_bond(
        bond,
        MarketData(
            valuation_date=date(2026, 6, 15),
            market_clean_price=Decimal(clean_px_cents) / Decimal("100"),
        ),
        include_cash_flows=False,
    )
    assert res.ytm is not None
    assert res.ytw is not None
    assert res.ytw <= res.ytm


@settings(max_examples=80, deadline=None)
@given(
    issue_size=st.integers(min_value=100, max_value=5000),
    ed_tenths=st.integers(min_value=5, max_value=50),
    scale_mult=st.integers(min_value=100, max_value=5000),
)
def test_invariant_elasticity_shock_monotonicity_and_volume_bound(
    issue_size: int,
    ed_tenths: int,
    scale_mult: int,
) -> None:
    """Invariant 7: Demand shock monotonicity and cleared_volume <= total issue size."""
    ed = -Decimal(ed_tenths) / Decimal("10")
    scale_a = Decimal(scale_mult) * (Decimal("100") ** (-ed))
    inp = DemandCurveInput(
        issue_size=Decimal(issue_size),
        model_type="constant_elasticity",
        scale_a=scale_a,
        elasticity_ed=ed,
        min_price=Decimal("1"),
        max_price=Decimal("1000"),
    )
    res = clear_auction(inp)
    assert res.cleared_volume <= inp.issue_size

    by_shock = {s.shock_pct: s.clearing_price for s in res.shock_impacts}
    assert by_shock[Decimal("-25")] <= by_shock[Decimal("-10")] <= res.clearing_price
    assert res.clearing_price <= by_shock[Decimal("10")] <= by_shock[Decimal("25")]


@settings(max_examples=40, deadline=None)
@given(
    issue_size=st.integers(min_value=200, max_value=2000),
    q1=st.integers(min_value=100, max_value=1000),
    q2=st.integers(min_value=100, max_value=1000),
    q3=st.integers(min_value=100, max_value=1000),
)
def test_invariant_order_book_shock_monotonicity(
    issue_size: int, q1: int, q2: int, q3: int
) -> None:
    inp = DemandCurveInput(
        issue_size=Decimal(issue_size),
        model_type="order_book",
        bids=[
            OrderBookBid(bidder_id="B1", price=Decimal("102"), quantity=Decimal(q1)),
            OrderBookBid(bidder_id="B2", price=Decimal("100"), quantity=Decimal(q2)),
            OrderBookBid(bidder_id="B3", price=Decimal("98"), quantity=Decimal(q3)),
        ],
    )
    res = clear_auction(inp)
    assert res.cleared_volume <= inp.issue_size
    by_shock = {s.shock_pct: s.clearing_price for s in res.shock_impacts}
    assert by_shock[Decimal("-25")] <= by_shock[Decimal("-10")] <= res.clearing_price
    assert res.clearing_price <= by_shock[Decimal("10")] <= by_shock[Decimal("25")]


@settings(max_examples=30, deadline=None)
@given(seed=st.integers(min_value=1, max_value=10000))
def test_invariant_bit_exact_determinism_across_shuffled_batches(seed: int) -> None:
    """Invariant 8: Bit-exact determinism across shuffled batch inputs."""
    import random

    from src.benchmark.runner import generate_random_workload

    batch = generate_random_workload(count=25, seed=seed)
    ordered_hashes = {
        bond.bond_id: price_bond(bond, mkt, include_cash_flows=False).audit_hash
        for bond, mkt in batch
    }

    shuffled = list(batch)
    random.Random(seed + 999).shuffle(shuffled)
    shuffled_hashes = {
        bond.bond_id: price_bond(bond, mkt, include_cash_flows=False).audit_hash
        for bond, mkt in shuffled
    }
    assert ordered_hashes == shuffled_hashes

