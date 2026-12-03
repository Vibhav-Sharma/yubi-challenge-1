"""Deterministic fixed-point Decimal context and math primitives.

All core financial calculations execute under explicit 28-digit precision
with ROUND_HALF_EVEN (Banker's rounding) and zero IEEE-754 floating-point math.
"""

from __future__ import annotations

from contextlib import contextmanager
from decimal import Decimal, ROUND_HALF_EVEN, getcontext, localcontext
from typing import Iterator

DECIMAL_PRECISION = 28
DECIMAL_ROUNDING = ROUND_HALF_EVEN

ZERO = Decimal("0")
ONE = Decimal("1")
TWO = Decimal("2")
FOUR = Decimal("4")
TWELVE = Decimal("12")
HUNDRED = Decimal("100")
BASIS_POINT = Decimal("0.0001")
TEN_THOUSAND = Decimal("10000")
DAYS_360 = Decimal("360")
DAYS_365 = Decimal("365")
THIRTY = Decimal("30")


def configure_decimal_context() -> None:
    """Configure the thread/process default Decimal context."""
    ctx = getcontext()
    ctx.prec = DECIMAL_PRECISION
    ctx.rounding = DECIMAL_ROUNDING


@contextmanager
def decimal_context(prec: int = DECIMAL_PRECISION) -> Iterator[None]:
    """Run a block under an isolated Decimal context (prec=28, ROUND_HALF_EVEN)."""
    with localcontext() as ctx:
        ctx.prec = prec
        ctx.rounding = DECIMAL_ROUNDING
        yield


def d_pow(base: Decimal, exponent: Decimal) -> Decimal:
    """Compute base ** exponent in pure Decimal arithmetic."""
    if exponent == ZERO:
        return ONE
    if base == ZERO:
        if exponent < ZERO:
            raise ZeroDivisionError("Zero cannot be raised to a negative power.")
        return ZERO
    if base < ZERO:
        raise ValueError(f"Base must be positive for fractional power, got {base}.")
    with decimal_context():
        return base ** exponent


def d_exp(x: Decimal) -> Decimal:
    """Compute e ** x in pure Decimal arithmetic."""
    with decimal_context():
        return x.exp()


def d_ln(x: Decimal) -> Decimal:
    """Compute natural logarithm ln(x) in pure Decimal arithmetic."""
    if x <= ZERO:
        raise ValueError(f"Logarithm argument must be positive, got {x}.")
    with decimal_context():
        return x.ln()


def d_abs(x: Decimal) -> Decimal:
    """Absolute value of a Decimal."""
    return -x if x < ZERO else x


def quantize_display(value: Decimal, places: str = "0.00000001") -> Decimal:
    """Quantize a Decimal with ROUND_HALF_EVEN for clean reporting."""
    with decimal_context():
        return value.quantize(Decimal(places), rounding=DECIMAL_ROUNDING)


configure_decimal_context()

