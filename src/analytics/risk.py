"""Risk metrics, zero-curve bootstrapping, and pure-Decimal root-finding primitives.

ZERO floating-point (float) arithmetic is used anywhere in this module.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import AbstractSet, Callable

from src.conventions.day_count import DEFAULT_INDIAN_HOLIDAYS, year_fraction
from src.decimal_ctx import (
    BASIS_POINT,
    ONE,
    TWO,
    ZERO,
    d_abs,
    d_exp,
    d_ln,
    d_pow,
    decimal_context,
)
from src.models.schemas import (
    BondTermSheet,
    BondType,
    CashFlow,
    CouponFrequency,
    YieldCurvePoint,
)
from src.schedule.cashflow import build_exercise_cash_flows, generate_cash_flows

EFFECTIVE_DURATION_BUMP = Decimal("0.001")  # 10 bps
SOLVER_TOL = Decimal("1e-18")


def brent_solve(
    fn: Callable[[Decimal], Decimal],
    low: Decimal,
    high: Decimal,
    tol: Decimal = SOLVER_TOL,
    max_iter: int = 200,
) -> Decimal:
    """Find root of `fn(x) == 0` in `[low, high]` using pure-Decimal Brent's method."""
    with decimal_context():
        a = low
        b = high
        fa = fn(a)
        fb = fn(b)

        if d_abs(fa) <= tol:
            return a
        if d_abs(fb) <= tol:
            return b
        if (fa > ZERO and fb > ZERO) or (fa < ZERO and fb < ZERO):
            raise ValueError(
                f"Root is not bracketed in [{low}, {high}]: f(a)={fa}, f(b)={fb}."
            )

        c = a
        fc = fa
        d = b - a
        e = d
        eps_mach = Decimal("1e-24")

        for _ in range(max_iter):
            if (fb > ZERO and fc > ZERO) or (fb < ZERO and fc < ZERO):
                c = a
                fc = fa
                d = b - a
                e = d

            if d_abs(fc) < d_abs(fb):
                a, b, c = b, c, b
                fa, fb, fc = fb, fc, fb

            tol1 = TWO * eps_mach * d_abs(b) + tol / TWO
            xm = (c - b) / TWO

            if d_abs(xm) <= tol1 or fb == ZERO or d_abs(fb) <= tol:
                return b

            if d_abs(e) >= tol1 and d_abs(fa) > d_abs(fb):
                s = fb / fa
                if a == c:
                    p = TWO * xm * s
                    q = ONE - s
                else:
                    q = fa / fc
                    r = fb / fc
                    p = s * (TWO * xm * q * (q - r) - (b - a) * (r - ONE))
                    q = (q - ONE) * (r - ONE) * (s - ONE)

                if p > ZERO:
                    q = -q
                p = d_abs(p)

                min1 = Decimal("3") * xm * q - d_abs(tol1 * q)
                min2 = d_abs(e * q)
                if TWO * p < (min1 if min1 < min2 else min2):
                    e = d
                    d = p / q
                else:
                    d = xm
                    e = d
            else:
                d = xm
                e = d

            a = b
            fa = fb
            if d_abs(d) > tol1:
                b = b + d
            else:
                b = b + (tol1 if xm >= ZERO else -tol1)
            fb = fn(b)

        return b


def safeguarded_newton_brent(
    fn_and_deriv: Callable[[Decimal], tuple[Decimal, Decimal]],
    low: Decimal,
    high: Decimal,
    initial_guess: Decimal | None = None,
    tol: Decimal = SOLVER_TOL,
    max_iter: int = 200,
) -> Decimal:
    """Safeguarded Newton-Raphson solver with automatic fallback to Brent's method."""
    with decimal_context():
        a = low
        b = high
        fa, _ = fn_and_deriv(a)
        fb, _ = fn_and_deriv(b)

        if d_abs(fa) <= tol:
            return a
        if d_abs(fb) <= tol:
            return b
        if (fa > ZERO and fb > ZERO) or (fa < ZERO and fb < ZERO):
            raise ValueError(
                f"Root not bracketed in [{low}, {high}]: f(a)={fa}, f(b)={fb}."
            )

        # Ensure f(a) <= 0 <= f(b) or normalize by sign tracking
        if fa > ZERO:
            a, b = b, a
            fa, fb = fb, fa

        if initial_guess is not None and (
            (a < initial_guess < b) or (b < initial_guess < a)
        ):
            rts = initial_guess
        else:
            rts = (a + b) / TWO

        dx_old = d_abs(b - a)
        dx = dx_old
        f, df = fn_and_deriv(rts)

        for _ in range(max_iter):
            if d_abs(f) <= tol:
                return rts

            # Check if Newton step goes out of bounds or converges too slowly
            out_of_range = (
                df == ZERO
                or ((rts - b) * df - f) * ((rts - a) * df - f) >= ZERO
            )
            slow_step = d_abs(TWO * f) > d_abs(dx_old * df)

            if out_of_range or slow_step:
                # Bisect inside bracket; if bracket is tight or stalled, delegate to Brent
                dx_old = dx
                dx = (b - a) / TWO
                rts = a + dx
                if a == rts or d_abs(b - a) <= tol:
                    return rts
            else:
                dx_old = dx
                dx = f / df
                temp = rts
                rts = rts - dx
                if temp == rts:
                    return rts

            if d_abs(dx) <= tol:
                return rts

            f, df = fn_and_deriv(rts)
            if f < ZERO:
                a = rts
                fa = f
            else:
                b = rts
                fb = f

        # Final deterministic Brent polish if max_iter reached
        lo = a if a < b else b
        hi = b if b > a else a
        return brent_solve(lambda x: fn_and_deriv(x)[0], lo, hi, tol=tol, max_iter=max_iter)


@dataclass(frozen=True)
class ZeroCurve:
    """Bootstrapped zero-coupon discount curve with log-linear DF interpolation."""

    knots: tuple[tuple[Decimal, Decimal], ...]  # Sorted (tenor_years, discount_factor)

    def discount_factor(self, tenor_years: Decimal) -> Decimal:
        """Return DF(t) via log-linear interpolation (flat zero-rate extrapolation)."""
        with decimal_context():
            if tenor_years <= ZERO:
                return ONE
            if len(self.knots) <= 1:
                return ONE

            # Exact knot hit
            for t, df in self.knots:
                if t == tenor_years:
                    return df

            # Interior segment
            for idx in range(len(self.knots) - 1):
                t0, df0 = self.knots[idx]
                t1, df1 = self.knots[idx + 1]
                if t0 < tenor_years < t1:
                    ln_df0 = d_ln(df0)
                    ln_df1 = d_ln(df1)
                    weight = (tenor_years - t0) / (t1 - t0)
                    return d_exp(ln_df0 + weight * (ln_df1 - ln_df0))

            # Extrapolation beyond max tenor using last observed continuous zero rate
            t_last, df_last = self.knots[-1]
            if t_last <= ZERO:
                return ONE
            zero_rate_last = -d_ln(df_last) / t_last
            return d_exp(-zero_rate_last * tenor_years)

    def zero_rate(self, tenor_years: Decimal) -> Decimal:
        """Return continuously compounded zero rate z(t) = -ln(DF(t)) / t."""
        with decimal_context():
            if tenor_years <= ZERO:
                return ZERO
            return -d_ln(self.discount_factor(tenor_years)) / tenor_years

    def bumped(self, shift: Decimal) -> ZeroCurve:
        """Return a parallel-shifted ZeroCurve with continuous zero rates shifted by `shift`."""
        with decimal_context():
            new_knots: list[tuple[Decimal, Decimal]] = []
            for t, df in self.knots:
                if t <= ZERO:
                    new_knots.append((t, ONE))
                else:
                    new_knots.append((t, df * d_exp(-shift * t)))
            return ZeroCurve(knots=tuple(new_knots))


def _interp_knots(knots: list[tuple[Decimal, Decimal]], tenor: Decimal) -> Decimal:
    """Log-linear DF interpolation over an in-progress knot list."""
    if tenor <= ZERO:
        return ONE
    for t, df in knots:
        if t == tenor:
            return df
    for idx in range(len(knots) - 1):
        t0, df0 = knots[idx]
        t1, df1 = knots[idx + 1]
        if t0 < tenor < t1:
            ln0 = d_ln(df0)
            ln1 = d_ln(df1)
            return d_exp(ln0 + ((tenor - t0) / (t1 - t0)) * (ln1 - ln0))
    t_last, df_last = knots[-1]
    if t_last <= ZERO:
        return ONE
    z_last = -d_ln(df_last) / t_last
    return d_exp(-z_last * tenor)


def bootstrap_zero_curve(points: list[YieldCurvePoint]) -> ZeroCurve:
    """Bootstrap a ZeroCurve from par yields, zero rates, or discount factors."""
    with decimal_context():
        sorted_pts = sorted(points, key=lambda p: p.tenor_years)
        knots: list[tuple[Decimal, Decimal]] = [(ZERO, ONE)]

        for pt in sorted_pts:
            t_mat = pt.tenor_years
            if pt.discount_factor is not None:
                knots.append((t_mat, pt.discount_factor))
                continue

            if pt.zero_rate is not None:
                f = pt.frequency.periods_per_year
                if f == 0:
                    df = d_exp(-pt.zero_rate * t_mat)
                else:
                    f_dec = Decimal(f)
                    df = d_pow(ONE + pt.zero_rate / f_dec, -(t_mat * f_dec))
                knots.append((t_mat, df))
                continue

            # Par yield bootstrapping
            assert pt.par_yield is not None
            f = pt.frequency.periods_per_year
            if f == 0:
                f = 1
            f_dec = Decimal(f)
            dt = ONE / f_dec
            c = pt.par_yield

            # Build par-bond coupon dates backward from t_mat down to > 0
            rev_times: list[Decimal] = [t_mat]
            step = 1
            while True:
                prev_t = t_mat - Decimal(step) * dt
                if prev_t <= Decimal("1e-12"):
                    break
                rev_times.append(prev_t)
                step += 1
            rev_times.reverse()
            coupon_times = rev_times

            # Build accruals between coupon times
            dcfs: list[Decimal] = []
            prev = ZERO
            for ct in coupon_times:
                dcfs.append(ct - prev)
                prev = ct

            def par_residual(df_t: Decimal) -> Decimal:
                trial_knots = [*knots, (t_mat, df_t)]
                pv = ZERO
                for idx, (ct, dcf) in enumerate(zip(coupon_times, dcfs)):
                    cf_amt = c * dcf
                    if idx == len(coupon_times) - 1:
                        cf_amt += ONE
                    pv += cf_amt * _interp_knots(trial_knots, ct)
                return pv - ONE

            df_sol = brent_solve(
                par_residual,
                Decimal("1e-12"),
                Decimal("2.5"),
                tol=Decimal("1e-22"),
            )
            knots.append((t_mat, df_sol))

        return ZeroCurve(knots=tuple(knots))


def _compounding_frequency(bond: BondTermSheet) -> int:
    """Return compounding periods per year (2 for zero-coupon BEY)."""
    f = bond.coupon_frequency.periods_per_year
    return f if f > 0 else 2


def cash_flow_period_times(
    bond: BondTermSheet,
    cash_flows: list[CashFlow],
    settlement_date: date,
) -> list[tuple[CashFlow, Decimal]]:
    """Return future cash flows paired with compounding-period times n_k from settlement_date."""
    with decimal_context():
        f = _compounding_frequency(bond)
        f_dec = Decimal(f)
        dcc = bond.day_count_convention

        future = [cf for cf in cash_flows if cf.accrual_end > settlement_date]
        if not future:
            return []

        if bond.coupon_frequency == CouponFrequency.ZERO_COUPON:
            cf = future[0]
            t_yrs = year_fraction(
                settlement_date,
                cf.accrual_end,
                dcc,
                ref_start=cf.accrual_start,
                ref_end=cf.accrual_end,
                frequency=1,
            )
            return [(cf, t_yrs * f_dec)]

        result: list[tuple[CashFlow, Decimal]] = []
        cum_periods = ZERO

        for idx, cf in enumerate(future):
            seg_start = settlement_date if idx == 0 else cf.accrual_start
            seg_dcf = year_fraction(
                seg_start,
                cf.accrual_end,
                dcc,
                ref_start=cf.accrual_start,
                ref_end=cf.accrual_end,
                frequency=f,
            )
            cum_periods += seg_dcf * f_dec
            result.append((cf, cum_periods))

        return result


def cash_flow_year_times(
    bond: BondTermSheet,
    cash_flows: list[CashFlow],
    settlement_date: date,
) -> list[tuple[CashFlow, Decimal]]:
    """Return future cash flows paired with exact year fractions t_k from settlement_date."""
    with decimal_context():
        f_dec = Decimal(_compounding_frequency(bond))
        return [(cf, n_k / f_dec) for cf, n_k in cash_flow_period_times(bond, cash_flows, settlement_date)]


def discount_cash_flows_flat(
    bond: BondTermSheet,
    cash_flows: list[CashFlow],
    settlement_date: date,
    annual_yield: Decimal,
) -> tuple[Decimal, Decimal, Decimal]:
    """Return (dirty_price, dP/dy, d2P/dy2) under flat yield `annual_yield`."""
    with decimal_context():
        f = _compounding_frequency(bond)
        f_dec = Decimal(f)
        base = ONE + annual_yield / f_dec
        if base <= ZERO:
            raise ValueError(
                f"Yield {annual_yield} makes periodic compounding factor (1 + y/{f}) <= 0."
            )

        period_cfs = cash_flow_period_times(bond, cash_flows, settlement_date)
        dirty = ZERO
        dp_dy = ZERO
        d2p_dy2 = ZERO

        for cf, n_k in period_cfs:
            amt = cf.total_amount
            df = d_pow(base, -n_k)
            pv = amt * df
            dirty += pv
            # d(df)/dy = -(n_k / f) * df / base
            dp_dy += -(n_k / f_dec) * pv / base
            # d2(df)/dy2 = (n_k / f) * ((n_k + 1) / f) * df / base^2
            d2p_dy2 += (n_k / f_dec) * ((n_k + ONE) / f_dec) * pv / (base * base)

        return dirty, dp_dy, d2p_dy2


def discount_cash_flows_curve(
    bond: BondTermSheet,
    cash_flows: list[CashFlow],
    settlement_date: date,
    curve: ZeroCurve,
) -> Decimal:
    """Return dirty price by discounting cash flows against a bootstrapped ZeroCurve."""
    with decimal_context():
        year_cfs = cash_flow_year_times(bond, cash_flows, settlement_date)
        dirty = ZERO
        for cf, t_k in year_cfs:
            dirty += cf.total_amount * curve.discount_factor(t_k)
        return dirty


def _option_adjusted_flat_dirty_price(
    bond: BondTermSheet,
    base_cfs: list[CashFlow],
    settlement_date: date,
    annual_yield: Decimal,
    holidays: AbstractSet[date],
) -> Decimal:
    """Static option-capped/floored dirty price at `annual_yield` for effective duration."""
    with decimal_context():
        dirty_mat, _, _ = discount_cash_flows_flat(bond, base_cfs, settlement_date, annual_yield)
        price = dirty_mat

        future_calls = [c for c in bond.call_schedule if c.option_date > settlement_date]
        future_puts = [p for p in bond.put_schedule if p.option_date > settlement_date]

        if future_calls:
            for item in future_calls:
                ex_cfs = build_exercise_cash_flows(bond, item, holidays)
                ex_dirty, _, _ = discount_cash_flows_flat(
                    bond, ex_cfs, settlement_date, annual_yield
                )
                if ex_dirty < price:
                    price = ex_dirty

        if future_puts:
            for item in future_puts:
                ex_cfs = build_exercise_cash_flows(bond, item, holidays)
                ex_dirty, _, _ = discount_cash_flows_flat(
                    bond, ex_cfs, settlement_date, annual_yield
                )
                if ex_dirty > price:
                    price = ex_dirty

        return price


def compute_risk_metrics(
    bond: BondTermSheet,
    cash_flows: list[CashFlow],
    settlement_date: date,
    effective_yield: Decimal,
    dirty_price: Decimal,
    curve: ZeroCurve | None = None,
    holidays: AbstractSet[date] = DEFAULT_INDIAN_HOLIDAYS,
) -> dict[str, Decimal | None]:
    """Compute Macaulay Duration, Modified Duration, Effective Duration, Convexity, DV01, PV01."""
    with decimal_context():
        if dirty_price <= ZERO or settlement_date >= bond.maturity_date:
            return {
                "macaulay_duration": ZERO,
                "modified_duration": ZERO,
                "effective_duration": ZERO if (bond.call_schedule or bond.put_schedule) else None,
                "convexity": ZERO,
                "dv01": ZERO,
                "pv01": ZERO,
            }

        f = _compounding_frequency(bond)
        f_dec = Decimal(f)
        base = ONE + effective_yield / f_dec

        period_cfs = cash_flow_period_times(bond, cash_flows, settlement_date)
        weighted_time_pv = ZERO
        pv_total = ZERO

        for cf, n_k in period_cfs:
            t_k = n_k / f_dec
            if curve is not None:
                pv = cf.total_amount * curve.discount_factor(t_k)
            else:
                pv = cf.total_amount * d_pow(base, -n_k)
            pv_total += pv
            weighted_time_pv += t_k * pv

        if len(period_cfs) == 1:
            macaulay_dur = period_cfs[0][1] / f_dec
        else:
            macaulay_dur = weighted_time_pv / pv_total if pv_total > ZERO else ZERO

        # Analytical derivatives under effective flat yield
        p_flat, dp_dy, d2p_dy2 = discount_cash_flows_flat(
            bond, cash_flows, settlement_date, effective_yield
        )
        modified_dur = (-dp_dy / p_flat) if p_flat > ZERO else ZERO
        convexity = (d2p_dy2 / p_flat) if p_flat > ZERO else ZERO

        # DV01: central finite difference for 1bp parallel yield shift
        p_up, _, _ = discount_cash_flows_flat(
            bond, cash_flows, settlement_date, effective_yield + BASIS_POINT
        )
        p_down, _, _ = discount_cash_flows_flat(
            bond, cash_flows, settlement_date, effective_yield - BASIS_POINT
        )
        dv01 = (p_down - p_up) / TWO

        # PV01: 1bp shift on zero curve if curve present, else equal to DV01
        if curve is not None:
            c_up = curve.bumped(BASIS_POINT)
            c_down = curve.bumped(-BASIS_POINT)
            p_c_up = discount_cash_flows_curve(bond, cash_flows, settlement_date, c_up)
            p_c_down = discount_cash_flows_curve(bond, cash_flows, settlement_date, c_down)
            pv01 = (p_c_down - p_c_up) / TWO
        else:
            pv01 = dv01

        # Effective duration via finite-difference bump-and-reprice for callable/puttable bonds
        has_options = bool(bond.call_schedule or bond.put_schedule) or bond.bond_type in (
            BondType.CALLABLE,
            BondType.PUTTABLE,
            BondType.CALLABLE_PUTTABLE,
        )
        effective_dur: Decimal | None = None
        if has_options:
            bump = EFFECTIVE_DURATION_BUMP
            # Ensure bumped down yield remains in valid domain (1 + y/f > 0)
            min_valid = -f_dec + Decimal("0.01")
            if effective_yield - bump <= min_valid:
                bump = (effective_yield - min_valid) / TWO

            if bump > ZERO:
                p0 = _option_adjusted_flat_dirty_price(
                    bond, cash_flows, settlement_date, effective_yield, holidays
                )
                p_plus = _option_adjusted_flat_dirty_price(
                    bond, cash_flows, settlement_date, effective_yield + bump, holidays
                )
                p_minus = _option_adjusted_flat_dirty_price(
                    bond, cash_flows, settlement_date, effective_yield - bump, holidays
                )
                effective_dur = (p_minus - p_plus) / (TWO * p0 * bump) if p0 > ZERO else ZERO
            else:
                effective_dur = modified_dur

        return {
            "macaulay_duration": macaulay_dur,
            "modified_duration": modified_dur,
            "effective_duration": effective_dur,
            "convexity": convexity,
            "dv01": dv01,
            "pv01": pv01,
        }

