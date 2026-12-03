"""Price Elasticity of Demand, Yield Elasticity, and Dutch Auction Clearing Engine.

Pure Decimal arithmetic (prec=28, ROUND_HALF_EVEN).
"""

from __future__ import annotations

from collections import defaultdict
from decimal import Decimal

from src.conventions.day_count import build_holiday_set
from src.decimal_ctx import (
    HUNDRED,
    ONE,
    TEN_THOUSAND,
    TWO,
    ZERO,
    d_pow,
    decimal_context,
)
from src.models.schemas import (
    BondTermSheet,
    DemandCurveInput,
    ElasticityResult,
    MarketData,
    OrderBookBid,
    ShockImpact,
)
from src.pricing.engine import canonical_audit_hash, solve_yield_for_cash_flows
from src.schedule.cashflow import accrued_interest_for_date, generate_cash_flows

DEFAULT_SHOCKS: tuple[Decimal, ...] = (
    Decimal("-0.25"),
    Decimal("-0.10"),
    Decimal("0.10"),
    Decimal("0.25"),
)


def _clamp(val: Decimal, lo: Decimal, hi: Decimal) -> Decimal:
    if val < lo:
        return lo
    if val > hi:
        return hi
    return val


def _clean_price_to_yield(
    clean_price: Decimal,
    bond: BondTermSheet | None,
    market_data: MarketData | None,
) -> Decimal | None:
    if bond is None:
        return None
    holidays = (
        build_holiday_set(market_data.holidays, market_data.use_default_indian_holidays)
        if market_data is not None
        else build_holiday_set()
    )
    cfs = generate_cash_flows(bond, holidays)
    accrued = accrued_interest_for_date(bond, bond.settlement_date, cfs, holidays)
    dirty = clean_price + accrued
    if dirty <= ZERO:
        return None
    return solve_yield_for_cash_flows(bond, cfs, bond.settlement_date, dirty, bond.coupon_rate)


def _aggregate_order_book(bids: list[OrderBookBid]) -> list[tuple[Decimal, Decimal]]:
    """Aggregate bids by price descending into cumulative (price, cum_quantity) levels."""
    by_price: dict[Decimal, Decimal] = defaultdict(lambda: ZERO)
    for bid in bids:
        by_price[bid.price] += bid.quantity

    sorted_prices = sorted(by_price.keys(), reverse=True)
    levels: list[tuple[Decimal, Decimal]] = []
    cum = ZERO
    for p in sorted_prices:
        cum += by_price[p]
        levels.append((p, cum))
    return levels


def _order_book_demand_at_price(
    levels: list[tuple[Decimal, Decimal]],
    price: Decimal,
) -> Decimal:
    """Evaluate piecewise-linear cumulative demand Q(P) from descending (P, Q_cum) levels."""
    if not levels:
        return ZERO
    p_top, q_top = levels[0]
    p_bot, q_bot = levels[-1]
    if price >= p_top:
        return q_top
    if price <= p_bot:
        return q_bot

    for idx in range(len(levels) - 1):
        p_hi, q_lo = levels[idx]
        p_lo, q_hi = levels[idx + 1]
        if p_lo <= price <= p_hi:
            if p_hi == p_lo:
                return q_hi
            frac = (p_hi - price) / (p_hi - p_lo)
            return q_lo + frac * (q_hi - q_lo)
    return q_bot


def _clear_constant_elasticity(
    issue_size: Decimal,
    scale_a: Decimal,
    elasticity_ed: Decimal,
    min_price: Decimal,
    max_price: Decimal,
    demand_multiplier: Decimal = ONE,
) -> tuple[Decimal, Decimal, Decimal, Decimal, Decimal]:
    """Clear Q(P) = multiplier * A * P^(E_d) against issue_size.

    Returns (clearing_price, cleared_volume, demand_at_clear, point_ed, arc_ed).
    """
    eff_a = scale_a * demand_multiplier
    if eff_a <= ZERO:
        return min_price, ZERO, ZERO, elasticity_ed, elasticity_ed

    # P* = (S / eff_A)^(1 / E_d)
    inv_ed = ONE / elasticity_ed
    raw_price = d_pow(issue_size / eff_a, inv_ed)
    clearing_price = _clamp(raw_price, min_price, max_price)

    demand_at_clear = eff_a * d_pow(clearing_price, elasticity_ed)
    cleared_volume = min(issue_size, demand_at_clear)

    p_lo = max(min_price, clearing_price * Decimal("0.99"))
    p_hi = min(max_price, clearing_price * Decimal("1.01"))
    if p_hi > p_lo:
        q1 = eff_a * d_pow(p_lo, elasticity_ed)
        q2 = eff_a * d_pow(p_hi, elasticity_ed)
        arc_ed = ((q2 - q1) / ((q1 + q2) / TWO)) / ((p_hi - p_lo) / ((p_lo + p_hi) / TWO))
    else:
        arc_ed = elasticity_ed

    return clearing_price, cleared_volume, demand_at_clear, elasticity_ed, arc_ed


def _clear_order_book(
    issue_size: Decimal,
    levels: list[tuple[Decimal, Decimal]],
    min_price: Decimal,
    max_price: Decimal,
    demand_multiplier: Decimal = ONE,
) -> tuple[Decimal, Decimal, Decimal, Decimal, Decimal, Decimal]:
    """Clear a piecewise-linear order book scaled by `demand_multiplier`.

    Returns (clearing_price, cleared_volume, demand_at_clear, total_book_demand, point_ed, arc_ed).
    """
    scaled = [(p, q * demand_multiplier) for p, q in levels]
    p_top, q_top = scaled[0]
    p_bot, q_bot = scaled[-1]

    if len(scaled) == 1:
        cp = _clamp(p_top, min_price, max_price)
        cleared = min(issue_size, q_top)
        return cp, cleared, q_top, q_bot, ZERO, ZERO

    if issue_size <= q_top:
        clearing_price = _clamp(p_top, min_price, max_price)
        slope = (scaled[1][1] - scaled[0][1]) / (scaled[1][0] - scaled[0][0])
        demand_at_clear = q_top
        cleared_volume = issue_size
    elif issue_size >= q_bot:
        clearing_price = _clamp(p_bot, min_price, max_price)
        slope = (scaled[-1][1] - scaled[-2][1]) / (scaled[-1][0] - scaled[-2][0])
        demand_at_clear = q_bot
        cleared_volume = min(issue_size, q_bot)
    else:
        clearing_price = p_bot
        slope = ZERO
        for idx in range(len(scaled) - 1):
            p_hi, q_lo = scaled[idx]
            p_lo, q_hi = scaled[idx + 1]
            if q_lo <= issue_size <= q_hi:
                if q_hi == q_lo:
                    clearing_price = p_hi
                    slope = ZERO
                else:
                    frac = (issue_size - q_lo) / (q_hi - q_lo)
                    clearing_price = p_hi - frac * (p_hi - p_lo)
                    slope = (q_hi - q_lo) / (p_lo - p_hi)
                break
        clearing_price = _clamp(clearing_price, min_price, max_price)
        demand_at_clear = _order_book_demand_at_price(scaled, clearing_price)
        cleared_volume = min(issue_size, demand_at_clear)

    point_ed = (
        slope * (clearing_price / demand_at_clear)
        if demand_at_clear > ZERO
        else ZERO
    )

    p_lo_band = max(p_bot, clearing_price * Decimal("0.99"))
    p_hi_band = min(p_top, clearing_price * Decimal("1.01"))
    if p_hi_band > p_lo_band:
        q1 = _order_book_demand_at_price(scaled, p_lo_band)
        q2 = _order_book_demand_at_price(scaled, p_hi_band)
        if q1 + q2 > ZERO and q1 != q2:
            arc_ed = ((q2 - q1) / ((q1 + q2) / TWO)) / (
                (p_hi_band - p_lo_band) / ((p_lo_band + p_hi_band) / TWO)
            )
        else:
            arc_ed = point_ed
    else:
        arc_ed = point_ed

    return clearing_price, cleared_volume, demand_at_clear, q_bot, point_ed, arc_ed


def clear_auction(demand_input: DemandCurveInput) -> ElasticityResult:
    """Run Dutch Auction / Book-Building clearing, elasticity, and shock analysis."""
    with decimal_context():
        issue_size = demand_input.issue_size

        if demand_input.model_type == "constant_elasticity":
            assert demand_input.scale_a is not None
            assert demand_input.elasticity_ed is not None
            scale_a = demand_input.scale_a
            ed = demand_input.elasticity_ed

            (
                clearing_price,
                cleared_volume,
                demand_at_clear,
                point_ed,
                arc_ed,
            ) = _clear_constant_elasticity(
                issue_size=issue_size,
                scale_a=scale_a,
                elasticity_ed=ed,
                min_price=demand_input.min_price,
                max_price=demand_input.max_price,
                demand_multiplier=ONE,
            )
            oversubscription_ratio = demand_at_clear / issue_size
        else:
            levels = _aggregate_order_book(demand_input.bids)
            (
                clearing_price,
                cleared_volume,
                demand_at_clear,
                total_book_demand,
                point_ed,
                arc_ed,
            ) = _clear_order_book(
                issue_size=issue_size,
                levels=levels,
                min_price=demand_input.min_price,
                max_price=demand_input.max_price,
                demand_multiplier=ONE,
            )
            oversubscription_ratio = total_book_demand / issue_size

        clearing_yield = _clean_price_to_yield(
            clearing_price,
            demand_input.bond_term_sheet,
            demand_input.market_data,
        )

        # Yield elasticity (dQ/Q) / (dy/y) around clearing price
        yield_elasticity: Decimal | None = None
        if (
            clearing_yield is not None
            and clearing_yield != ZERO
            and demand_input.bond_term_sheet is not None
        ):
            p_lo = max(demand_input.min_price, clearing_price * Decimal("0.99"))
            p_hi = min(demand_input.max_price, clearing_price * Decimal("1.01"))
            if p_hi > p_lo:
                y_lo = _clean_price_to_yield(
                    p_lo, demand_input.bond_term_sheet, demand_input.market_data
                )
                y_hi = _clean_price_to_yield(
                    p_hi, demand_input.bond_term_sheet, demand_input.market_data
                )
                if demand_input.model_type == "constant_elasticity":
                    assert demand_input.scale_a is not None and demand_input.elasticity_ed is not None
                    q1 = demand_input.scale_a * d_pow(p_lo, demand_input.elasticity_ed)
                    q2 = demand_input.scale_a * d_pow(p_hi, demand_input.elasticity_ed)
                else:
                    q1 = _order_book_demand_at_price(levels, p_lo)
                    q2 = _order_book_demand_at_price(levels, p_hi)
                if y_lo is not None and y_hi is not None and y_hi != y_lo and (q1 + q2) > ZERO:
                    y_mid = (y_lo + y_hi) / TWO
                    if y_mid != ZERO:
                        pct_dq = (q2 - q1) / ((q1 + q2) / TWO)
                        pct_dy = (y_hi - y_lo) / y_mid
                        yield_elasticity = pct_dq / pct_dy

        shock_impacts: list[ShockImpact] = []
        for shock in DEFAULT_SHOCKS:
            mult = ONE + shock
            if demand_input.model_type == "constant_elasticity":
                assert demand_input.scale_a is not None and demand_input.elasticity_ed is not None
                s_price, _, _, _, _ = _clear_constant_elasticity(
                    issue_size=issue_size,
                    scale_a=demand_input.scale_a,
                    elasticity_ed=demand_input.elasticity_ed,
                    min_price=demand_input.min_price,
                    max_price=demand_input.max_price,
                    demand_multiplier=mult,
                )
                shocked_q_base = demand_at_clear * mult
            else:
                s_price, _, _, _, _, _ = _clear_order_book(
                    issue_size=issue_size,
                    levels=levels,
                    min_price=demand_input.min_price,
                    max_price=demand_input.max_price,
                    demand_multiplier=mult,
                )
                shocked_q_base = demand_at_clear * mult

            s_yield = _clean_price_to_yield(
                s_price, demand_input.bond_term_sheet, demand_input.market_data
            )
            impact_abs = s_price - clearing_price
            impact_pct = (impact_abs / clearing_price) * HUNDRED if clearing_price > ZERO else ZERO
            yield_impact_bps = (
                (s_yield - clearing_yield) * TEN_THOUSAND
                if (s_yield is not None and clearing_yield is not None)
                else None
            )

            shock_impacts.append(
                ShockImpact(
                    shock_pct=shock * HUNDRED,
                    shocked_demand_at_base_price=shocked_q_base,
                    clearing_price=s_price,
                    clearing_yield=s_yield,
                    price_impact_abs=impact_abs,
                    price_impact_pct=impact_pct,
                    yield_impact_bps=yield_impact_bps,
                )
            )

        core_output = {
            "clearing_price": clearing_price,
            "clearing_yield": clearing_yield,
            "cleared_volume": cleared_volume,
            "total_demand_at_clear": demand_at_clear,
            "oversubscription_ratio": oversubscription_ratio,
            "point_price_elasticity": point_ed,
            "arc_price_elasticity": arc_ed,
            "yield_elasticity": yield_elasticity,
            "shock_impacts": shock_impacts,
        }
        audit_hash = canonical_audit_hash(demand_input, core_output)

        return ElasticityResult(
            clearing_price=clearing_price,
            clearing_yield=clearing_yield,
            cleared_volume=cleared_volume,
            total_demand_at_clear=demand_at_clear,
            oversubscription_ratio=oversubscription_ratio,
            point_price_elasticity=point_ed,
            arc_price_elasticity=arc_ed,
            yield_elasticity=yield_elasticity,
            shock_impacts=shock_impacts,
            audit_hash=audit_hash,
        )

