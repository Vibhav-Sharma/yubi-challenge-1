"""Strict Pydantic v2 schemas using Decimal for exact fixed-income modeling."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from enum import Enum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class DayCountConvention(str, Enum):
    """Supported day-count conventions."""

    ACT_ACT_ISMA = "ACT/ACT_ISMA"
    ACT_365F = "ACT/365F"
    ACT_360 = "ACT/360"
    THIRTY_360_US = "30/360_US"
    THIRTY_E_360 = "30E/360"


class BusinessDayConvention(str, Enum):
    """Supported business-day roll conventions."""

    UNADJUSTED = "UNADJUSTED"
    FOLLOWING = "FOLLOWING"
    MODIFIED_FOLLOWING = "MODIFIED_FOLLOWING"
    PRECEDING = "PRECEDING"


class CouponFrequency(str, Enum):
    """Coupon payment frequency."""

    ANNUAL = "ANNUAL"
    SEMI_ANNUAL = "SEMI_ANNUAL"
    QUARTERLY = "QUARTERLY"
    MONTHLY = "MONTHLY"
    ZERO_COUPON = "ZERO_COUPON"

    @property
    def periods_per_year(self) -> int:
        mapping = {
            CouponFrequency.ANNUAL: 1,
            CouponFrequency.SEMI_ANNUAL: 2,
            CouponFrequency.QUARTERLY: 4,
            CouponFrequency.MONTHLY: 12,
            CouponFrequency.ZERO_COUPON: 0,
        }
        return mapping[self]

    @property
    def months_per_period(self) -> int:
        mapping = {
            CouponFrequency.ANNUAL: 12,
            CouponFrequency.SEMI_ANNUAL: 6,
            CouponFrequency.QUARTERLY: 3,
            CouponFrequency.MONTHLY: 1,
            CouponFrequency.ZERO_COUPON: 0,
        }
        return mapping[self]


class StubType(str, Enum):
    """Coupon schedule stub placement."""

    NONE = "NONE"
    AUTO = "AUTO"
    SHORT_FIRST = "SHORT_FIRST"
    LONG_FIRST = "LONG_FIRST"
    SHORT_LAST = "SHORT_LAST"
    LONG_LAST = "LONG_LAST"


class BondType(str, Enum):
    """Supported bond structural archetypes."""

    FIXED = "FIXED"
    ZERO_COUPON = "ZERO_COUPON"
    STEP_UP = "STEP_UP"
    AMORTIZING = "AMORTIZING"
    CALLABLE = "CALLABLE"
    PUTTABLE = "PUTTABLE"
    CALLABLE_PUTTABLE = "CALLABLE_PUTTABLE"


class StepCouponRule(BaseModel):
    """Step-up or step-down coupon rate effective on or after effective_date."""

    model_config = ConfigDict(extra="forbid")

    effective_date: date
    coupon_rate: Decimal = Field(ge=Decimal("0"))


class AmortizationStep(BaseModel):
    """Scheduled principal amortization event."""

    model_config = ConfigDict(extra="forbid")

    payment_date: date
    principal_pct: Decimal = Field(gt=Decimal("0"), le=Decimal("1"))


class OptionScheduleItem(BaseModel):
    """Embedded call or put option exercise date and strike price."""

    model_config = ConfigDict(extra="forbid")

    option_date: date
    strike_price: Decimal = Field(gt=Decimal("0"))


class BondTermSheet(BaseModel):
    """Complete contractual specification of a fixed-income security."""

    model_config = ConfigDict(extra="forbid")

    bond_id: str = Field(default="BOND-001", min_length=1)
    bond_type: BondType = BondType.FIXED
    face_value: Decimal = Field(default=Decimal("100"), gt=Decimal("0"))
    coupon_rate: Decimal = Field(default=Decimal("0"), ge=Decimal("0"))
    coupon_frequency: CouponFrequency = CouponFrequency.SEMI_ANNUAL
    issue_date: date
    maturity_date: date
    settlement_date: date
    day_count_convention: DayCountConvention = DayCountConvention.ACT_ACT_ISMA
    business_day_convention: BusinessDayConvention = BusinessDayConvention.MODIFIED_FOLLOWING
    stub_type: StubType = StubType.AUTO
    step_schedule: list[StepCouponRule] = Field(default_factory=list)
    amortization_schedule: list[AmortizationStep] = Field(default_factory=list)
    call_schedule: list[OptionScheduleItem] = Field(default_factory=list)
    put_schedule: list[OptionScheduleItem] = Field(default_factory=list)
    redemption_value: Decimal | None = Field(default=None, gt=Decimal("0"))
    currency: str = Field(default="INR", min_length=3, max_length=3)

    @field_validator("day_count_convention", mode="before")
    @classmethod
    def _normalize_dcc(cls, value: Any) -> Any:
        if isinstance(value, str):
            key = value.strip().upper()
            aliases = {
                "ACT/ACT": DayCountConvention.ACT_ACT_ISMA,
                "ACT/ACT (ISMA)": DayCountConvention.ACT_ACT_ISMA,
                "ACT/ACT_ISMA": DayCountConvention.ACT_ACT_ISMA,
                "ACT/365": DayCountConvention.ACT_365F,
                "ACT/365F": DayCountConvention.ACT_365F,
                "ACT/360": DayCountConvention.ACT_360,
                "30/360": DayCountConvention.THIRTY_360_US,
                "30/360 (US)": DayCountConvention.THIRTY_360_US,
                "30/360_US": DayCountConvention.THIRTY_360_US,
                "30E/360": DayCountConvention.THIRTY_E_360,
                "30E/360 (EUROBOND)": DayCountConvention.THIRTY_E_360,
            }
            if key in aliases:
                return aliases[key]
        return value

    @field_validator("coupon_frequency", mode="before")
    @classmethod
    def _normalize_frequency(cls, value: Any) -> Any:
        if isinstance(value, int):
            int_map = {
                1: CouponFrequency.ANNUAL,
                2: CouponFrequency.SEMI_ANNUAL,
                4: CouponFrequency.QUARTERLY,
                12: CouponFrequency.MONTHLY,
                0: CouponFrequency.ZERO_COUPON,
            }
            if value in int_map:
                return int_map[value]
        if isinstance(value, str):
            key = value.strip().upper().replace("-", "_")
            aliases = {
                "ANNUAL": CouponFrequency.ANNUAL,
                "SEMI_ANNUAL": CouponFrequency.SEMI_ANNUAL,
                "SEMIANNUAL": CouponFrequency.SEMI_ANNUAL,
                "QUARTERLY": CouponFrequency.QUARTERLY,
                "MONTHLY": CouponFrequency.MONTHLY,
                "ZERO_COUPON": CouponFrequency.ZERO_COUPON,
                "ZERO": CouponFrequency.ZERO_COUPON,
            }
            if key in aliases:
                return aliases[key]
        return value

    @model_validator(mode="after")
    def _validate_dates_and_schedules(self) -> BondTermSheet:
        if self.maturity_date <= self.issue_date:
            raise ValueError("maturity_date must be strictly after issue_date.")
        if self.settlement_date < self.issue_date:
            raise ValueError("settlement_date cannot precede issue_date.")
        if self.settlement_date > self.maturity_date:
            raise ValueError("settlement_date cannot exceed maturity_date.")

        if self.bond_type == BondType.ZERO_COUPON or self.coupon_frequency == CouponFrequency.ZERO_COUPON:
            if self.coupon_rate != Decimal("0"):
                raise ValueError("Zero-coupon bonds must have coupon_rate == 0.")
            if self.step_schedule:
                raise ValueError("Zero-coupon bonds cannot define step_schedule.")
            if self.bond_type == BondType.ZERO_COUPON:
                self.coupon_frequency = CouponFrequency.ZERO_COUPON

        if self.step_schedule:
            sorted_steps = sorted(self.step_schedule, key=lambda x: x.effective_date)
            self.step_schedule = sorted_steps

        if self.amortization_schedule:
            sorted_amort = sorted(self.amortization_schedule, key=lambda x: x.payment_date)
            total_pct = sum((step.principal_pct for step in sorted_amort), Decimal("0"))
            if total_pct > Decimal("1"):
                raise ValueError("Total amortization principal_pct cannot exceed 1.")
            for step in sorted_amort:
                if step.payment_date <= self.issue_date or step.payment_date > self.maturity_date:
                    raise ValueError("Amortization payment_date must lie in (issue_date, maturity_date].")
            self.amortization_schedule = sorted_amort

        for item in self.call_schedule:
            if item.option_date <= self.issue_date or item.option_date > self.maturity_date:
                raise ValueError("Call option_date must lie in (issue_date, maturity_date].")
        self.call_schedule = sorted(self.call_schedule, key=lambda x: x.option_date)

        for item in self.put_schedule:
            if item.option_date <= self.issue_date or item.option_date > self.maturity_date:
                raise ValueError("Put option_date must lie in (issue_date, maturity_date].")
        self.put_schedule = sorted(self.put_schedule, key=lambda x: x.option_date)

        return self


class YieldCurvePoint(BaseModel):
    """Single point on a par-yield, zero-rate, or discount-factor curve."""

    model_config = ConfigDict(extra="forbid")

    tenor_years: Decimal = Field(gt=Decimal("0"))
    par_yield: Decimal | None = None
    zero_rate: Decimal | None = None
    discount_factor: Decimal | None = Field(default=None, gt=Decimal("0"))
    frequency: CouponFrequency = CouponFrequency.SEMI_ANNUAL

    @model_validator(mode="after")
    def _validate_quote(self) -> YieldCurvePoint:
        provided = sum(
            1 for val in (self.par_yield, self.zero_rate, self.discount_factor) if val is not None
        )
        if provided != 1:
            raise ValueError("Exactly one of par_yield, zero_rate, or discount_factor must be set.")
        return self


class MarketData(BaseModel):
    """Valuation market environment."""

    model_config = ConfigDict(extra="forbid")

    valuation_date: date
    flat_yield: Decimal | None = None
    yield_curve: list[YieldCurvePoint] = Field(default_factory=list)
    market_clean_price: Decimal | None = Field(default=None, gt=Decimal("0"))
    holidays: list[date] = Field(default_factory=list)
    use_default_indian_holidays: bool = True

    @model_validator(mode="after")
    def _validate_market_inputs(self) -> MarketData:
        if self.flat_yield is None and not self.yield_curve and self.market_clean_price is None:
            raise ValueError(
                "At least one of flat_yield, yield_curve, or market_clean_price must be provided."
            )
        if self.yield_curve:
            self.yield_curve = sorted(self.yield_curve, key=lambda p: p.tenor_years)
            tenors = [p.tenor_years for p in self.yield_curve]
            if len(set(tenors)) != len(tenors):
                raise ValueError("Yield curve tenors must be strictly unique.")
        return self


class CashFlow(BaseModel):
    """Single deterministic coupon and/or principal cash flow."""

    model_config = ConfigDict(extra="forbid")

    accrual_start: date
    accrual_end: date
    payment_date: date
    coupon_rate: Decimal
    accrual_fraction: Decimal
    coupon_amount: Decimal
    principal_amount: Decimal
    total_amount: Decimal
    remaining_principal: Decimal
    is_stub: bool = False


class PricingResult(BaseModel):
    """Complete valuation, yield, risk, and provenance output."""

    model_config = ConfigDict(extra="forbid")

    bond_id: str
    clean_price: Decimal
    dirty_price: Decimal
    accrued_interest: Decimal
    ytm: Decimal | None = None
    ytc: Decimal | None = None
    ytw: Decimal | None = None
    ytw_exercise_date: date | None = None
    macaulay_duration: Decimal
    modified_duration: Decimal
    effective_duration: Decimal | None = None
    convexity: Decimal
    dv01: Decimal
    pv01: Decimal
    cash_flows: list[CashFlow] = Field(default_factory=list)
    audit_hash: str


class OrderBookBid(BaseModel):
    """Single institutional bid in a primary book-building or Dutch auction."""

    model_config = ConfigDict(extra="forbid")

    bidder_id: str = Field(min_length=1)
    price: Decimal = Field(gt=Decimal("0"))
    quantity: Decimal = Field(gt=Decimal("0"))


class DemandCurveInput(BaseModel):
    """Input specification for demand elasticity and auction clearing."""

    model_config = ConfigDict(extra="forbid", protected_namespaces=())

    issue_size: Decimal = Field(gt=Decimal("0"))
    model_type: Literal["constant_elasticity", "order_book"]
    scale_a: Decimal | None = Field(default=None, gt=Decimal("0"))
    elasticity_ed: Decimal | None = None
    bids: list[OrderBookBid] = Field(default_factory=list)
    min_price: Decimal = Field(default=Decimal("1"), gt=Decimal("0"))
    max_price: Decimal = Field(default=Decimal("500"), gt=Decimal("0"))
    bond_term_sheet: BondTermSheet | None = None
    market_data: MarketData | None = None

    @model_validator(mode="after")
    def _validate_model_params(self) -> DemandCurveInput:
        if self.max_price <= self.min_price:
            raise ValueError("max_price must exceed min_price.")
        if self.model_type == "constant_elasticity":
            if self.scale_a is None or self.elasticity_ed is None:
                raise ValueError("constant_elasticity requires scale_a and elasticity_ed.")
            if self.elasticity_ed >= Decimal("0"):
                raise ValueError("elasticity_ed must be negative for downward-sloping demand.")
        elif self.model_type == "order_book":
            if not self.bids:
                raise ValueError("order_book requires at least one bid.")
        return self


class ShockImpact(BaseModel):
    """Clearing impact under a demand shock scenario."""

    model_config = ConfigDict(extra="forbid")

    shock_pct: Decimal
    shocked_demand_at_base_price: Decimal
    clearing_price: Decimal
    clearing_yield: Decimal | None = None
    price_impact_abs: Decimal
    price_impact_pct: Decimal
    yield_impact_bps: Decimal | None = None


class ElasticityResult(BaseModel):
    """Primary/secondary auction clearing and elasticity metrics."""

    model_config = ConfigDict(extra="forbid")

    clearing_price: Decimal
    clearing_yield: Decimal | None = None
    cleared_volume: Decimal
    total_demand_at_clear: Decimal
    oversubscription_ratio: Decimal
    point_price_elasticity: Decimal
    arc_price_elasticity: Decimal
    yield_elasticity: Decimal | None = None
    shock_impacts: list[ShockImpact]
    audit_hash: str


class PricingRequest(BaseModel):
    """API request payload for single-bond pricing."""

    model_config = ConfigDict(extra="forbid")

    term_sheet: BondTermSheet
    market_data: MarketData
    include_cash_flows: bool = True


class BatchPricingRequest(BaseModel):
    """API request payload for batch bond pricing."""

    model_config = ConfigDict(extra="forbid")

    items: list[PricingRequest] = Field(min_length=1)
    include_cash_flows: bool = False


class BatchPricingResponse(BaseModel):
    """API response payload for batch bond pricing."""

    model_config = ConfigDict(extra="forbid")

    results: list[PricingResult]
    count: int

