"""High-precision bond pricing engine, YTM/YTC/YTW solvers, and audit hashing.

ZERO floating-point (float) arithmetic is used anywhere in this module.
"""

from __future__ import annotations

import hashlib
import json
from datetime import date
from decimal import Decimal
from enum import Enum
from typing import AbstractSet, Any

from pydantic import BaseModel

from src.analytics.risk import (
    ZeroCurve,
    bootstrap_zero_curve,
    compute_risk_metrics,
    discount_cash_flows_curve,
    discount_cash_flows_flat,
    safeguarded_newton_brent,
)
from src.conventions.day_count import DEFAULT_INDIAN_HOLIDAYS, build_holiday_set
from src.decimal_ctx import ONE, TWO, ZERO, decimal_context
from src.models.schemas import (
    BondTermSheet,
    CashFlow,
    CouponFrequency,
    MarketData,
    PricingResult,
)
from src.schedule.cashflow import (
    accrued_interest_for_date,
    build_exercise_cash_flows,
    generate_cash_flows,
)


def _canonicalize(obj: Any) -> Any:
    """Convert Pydantic models, Decimals, Dates, and Enums into deterministic JSON primitives."""
    if isinstance(obj, BaseModel):
        return _canonicalize(obj.model_dump(mode="python"))
    if isinstance(obj, Decimal):
        if obj == ZERO:
            return "0"
        return format(obj.normalize(), "f") if obj.is_finite() else str(obj)
    if isinstance(obj, date):
        return obj.isoformat()
    if isinstance(obj, Enum):
        return obj.value
    if isinstance(obj, dict):
        return {str(k): _canonicalize(v) for k, v in sorted(obj.items(), key=lambda item: str(item[0]))}
    if isinstance(obj, (list, tuple)):
        return [_canonicalize(item) for item in obj]
    return obj


def canonical_audit_hash(input_payload: Any, output_payload: Any) -> str:
    """Compute a deterministic SHA-256 hash over canonicalized (input, output) JSON."""
    payload = {
        "input": _canonicalize(input_payload),
        "output": _canonicalize(output_payload),
    }
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _accounting_quantum(dirty_raw: Decimal, accrued_raw: Decimal) -> Decimal:
    """Choose a scale-invariant Decimal quantum fitting well inside 28 significant digits."""
    max_exp = max(
        dirty_raw.adjusted() if dirty_raw != ZERO else 0,
        accrued_raw.adjusted() if accrued_raw != ZERO else 0,
        0,
    )
    # Keep >= 16 fractional digits for standard prices, and >= 22 sig-figs for extreme scales
    target_exp = min(-16, max_exp - 22)
    return Decimal(1).scaleb(target_exp)


def _align_accounting(
    dirty_raw: Decimal,
    accrued_raw: Decimal,
) -> tuple[Decimal, Decimal, Decimal]:
    """Align clean, accrued, and dirty prices so dirty == clean + accrued holds bit-exactly."""
    quantum = _accounting_quantum(dirty_raw, accrued_raw)
    accrued = accrued_raw.quantize(quantum)
    clean = (dirty_raw - accrued).quantize(quantum)
    dirty = clean + accrued
    return clean, dirty, accrued


def price_from_yield(
    bond: BondTermSheet,
    annual_yield: Decimal,
    holidays: AbstractSet[date] = DEFAULT_INDIAN_HOLIDAYS,
) -> tuple[Decimal, Decimal, Decimal]:
    """Return (clean_price, dirty_price, accrued_interest) for a given flat `annual_yield`."""
    with decimal_context():
        cfs = generate_cash_flows(bond, holidays)
        accrued_raw = accrued_interest_for_date(bond, bond.settlement_date, cfs, holidays)
        if bond.settlement_date >= bond.maturity_date:
            return ZERO, ZERO, ZERO
        dirty_raw, _, _ = discount_cash_flows_flat(bond, cfs, bond.settlement_date, annual_yield)
        return _align_accounting(dirty_raw, accrued_raw)


def solve_yield_for_cash_flows(
    bond: BondTermSheet,
    cash_flows: list[CashFlow],
    settlement_date: date,
    target_dirty_price: Decimal,
    initial_guess: Decimal | None = None,
) -> Decimal:
    """Solve for annualized yield matching `target_dirty_price` via safeguarded Newton + Brent."""
    with decimal_context():
        if target_dirty_price <= ZERO:
            raise ValueError("target_dirty_price must be positive to solve for yield.")

        future = [cf for cf in cash_flows if cf.accrual_end > settlement_date]
        if not future:
            return ZERO

        f = bond.coupon_frequency.periods_per_year
        if f == 0:
            f = 2
        f_dec = Decimal(f)
        domain_floor = -f_dec + Decimal("1e-8")

        def objective(y: Decimal) -> tuple[Decimal, Decimal]:
            dirty, dp_dy, _ = discount_cash_flows_flat(bond, cash_flows, settlement_date, y)
            return dirty - target_dirty_price, dp_dy

        # Bracket lower bound where f(low) >= 0 (price >= target)
        low = Decimal("-0.25")
        if low <= domain_floor:
            low = domain_floor / TWO
        f_low, _ = objective(low)
        steps = 0
        while f_low < ZERO and steps < 40:
            low = (low + (-f_dec)) / TWO
            if low <= domain_floor:
                low = domain_floor
                f_low, _ = objective(low)
                break
            f_low, _ = objective(low)
            steps += 1

        # Bracket upper bound where f(high) <= 0 (price <= target)
        high = Decimal("0.50")
        f_high, _ = objective(high)
        steps = 0
        while f_high > ZERO and steps < 40:
            high *= TWO
            f_high, _ = objective(high)
            steps += 1

        if f_low < ZERO or f_high > ZERO:
            raise ValueError(
                f"Failed to bracket yield root for target_dirty_price={target_dirty_price}: "
                f"f({low})={f_low}, f({high})={f_high}."
            )

        guess = initial_guess if initial_guess is not None else bond.coupon_rate
        if not (low < guess < high):
            guess = (low + high) / TWO

        return safeguarded_newton_brent(objective, low, high, initial_guess=guess)


def price_bond(
    bond: BondTermSheet,
    market_data: MarketData,
    include_cash_flows: bool = True,
) -> PricingResult:
    """Price a bond from flat yield, bootstrapped zero curve, or market clean price."""
    with decimal_context():
        holidays = build_holiday_set(
            extra_holidays=market_data.holidays,
            use_default_indian_holidays=market_data.use_default_indian_holidays,
        )
        cash_flows = generate_cash_flows(bond, holidays)
        accrued_raw = accrued_interest_for_date(bond, bond.settlement_date, cash_flows, holidays)
        accrued = accrued_raw.quantize(_accounting_quantum(accrued_raw, accrued_raw))

        curve: ZeroCurve | None = None
        ytm: Decimal | None = None

        if bond.settlement_date >= bond.maturity_date:
            dirty_price = ZERO
            clean_price = ZERO
            accrued = ZERO
            ytm = ZERO
        elif market_data.yield_curve:
            curve = bootstrap_zero_curve(market_data.yield_curve)
            dirty_raw = discount_cash_flows_curve(
                bond, cash_flows, bond.settlement_date, curve
            )
            clean_price, dirty_price, accrued = _align_accounting(dirty_raw, accrued_raw)
            ytm = solve_yield_for_cash_flows(
                bond, cash_flows, bond.settlement_date, dirty_price, bond.coupon_rate
            )
        elif market_data.flat_yield is not None:
            ytm = market_data.flat_yield
            dirty_raw, _, _ = discount_cash_flows_flat(
                bond, cash_flows, bond.settlement_date, ytm
            )
            clean_price, dirty_price, accrued = _align_accounting(dirty_raw, accrued_raw)
        else:
            assert market_data.market_clean_price is not None
            clean_price = market_data.market_clean_price
            accrued = accrued_raw.quantize(_accounting_quantum(clean_price, accrued_raw))
            dirty_price = clean_price + accrued
            ytm = solve_yield_for_cash_flows(
                bond, cash_flows, bond.settlement_date, dirty_price, bond.coupon_rate
            )

        # Yield-to-Call (YTC) and Yield-to-Worst (YTW)
        ytc: Decimal | None = None
        ytw: Decimal | None = ytm
        ytw_exercise_date: date | None = bond.maturity_date if ytm is not None else None

        future_calls = [c for c in bond.call_schedule if c.option_date > bond.settlement_date]
        if future_calls and dirty_price > ZERO:
            call_yields: list[tuple[Decimal, date]] = []
            for call_item in future_calls:
                ex_cfs = build_exercise_cash_flows(bond, call_item, holidays)
                ex_yield = solve_yield_for_cash_flows(
                    bond, ex_cfs, bond.settlement_date, dirty_price, ytm
                )
                call_yields.append((ex_yield, call_item.option_date))

            min_ytc, min_call_date = min(call_yields, key=lambda pair: pair[0])
            ytc = min_ytc
            if ytm is None or min_ytc < ytm:
                ytw = min_ytc
                ytw_exercise_date = min_call_date

        effective_y = ytm if ytm is not None else ZERO
        risk = compute_risk_metrics(
            bond=bond,
            cash_flows=cash_flows,
            settlement_date=bond.settlement_date,
            effective_yield=effective_y,
            dirty_price=dirty_price,
            curve=curve,
            holidays=holidays,
        )

        # Deterministic hash computed over full valuation state (independent of cash_flow display toggle)
        core_output = {
            "bond_id": bond.bond_id,
            "clean_price": clean_price,
            "dirty_price": dirty_price,
            "accrued_interest": accrued,
            "ytm": ytm,
            "ytc": ytc,
            "ytw": ytw,
            "ytw_exercise_date": ytw_exercise_date,
            "macaulay_duration": risk["macaulay_duration"],
            "modified_duration": risk["modified_duration"],
            "effective_duration": risk["effective_duration"],
            "convexity": risk["convexity"],
            "dv01": risk["dv01"],
            "pv01": risk["pv01"],
            "cash_flows": cash_flows,
        }
        audit_hash = canonical_audit_hash(
            {"term_sheet": bond, "market_data": market_data},
            core_output,
        )

        return PricingResult(
            bond_id=bond.bond_id,
            clean_price=clean_price,
            dirty_price=dirty_price,
            accrued_interest=accrued,
            ytm=ytm,
            ytc=ytc,
            ytw=ytw,
            ytw_exercise_date=ytw_exercise_date,
            macaulay_duration=risk["macaulay_duration"] or ZERO,
            modified_duration=risk["modified_duration"] or ZERO,
            effective_duration=risk["effective_duration"],
            convexity=risk["convexity"] or ZERO,
            dv01=risk["dv01"] or ZERO,
            pv01=risk["pv01"] or ZERO,
            cash_flows=cash_flows if include_cash_flows else [],
            audit_hash=audit_hash,
        )

