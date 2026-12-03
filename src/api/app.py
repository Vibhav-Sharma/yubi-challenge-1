"""Lightweight FastAPI wrapper for live demo and integration."""

from __future__ import annotations

from fastapi import FastAPI, HTTPException

from src.decimal_ctx import DECIMAL_PRECISION, DECIMAL_ROUNDING, configure_decimal_context
from src.elasticity.demand import clear_auction
from src.models.schemas import (
    BatchPricingRequest,
    BatchPricingResponse,
    DemandCurveInput,
    ElasticityResult,
    PricingRequest,
    PricingResult,
)
from src.pricing.engine import price_bond

configure_decimal_context()

app = FastAPI(
    title="Yubi High-Precision Bond Pricing Engine",
    version="1.0.0",
    description="Deterministic Decimal(prec=28, ROUND_HALF_EVEN) fixed-income pricing, risk, and auction clearing API.",
)


@app.get("/health")
def health() -> dict[str, object]:
    """Liveness and arithmetic configuration probe."""
    return {
        "status": "ok",
        "decimal_precision": DECIMAL_PRECISION,
        "rounding": str(DECIMAL_ROUNDING),
    }


@app.post("/price", response_model=PricingResult)
def price_single(request: PricingRequest) -> PricingResult:
    """Price a single bond and compute yield/risk metrics."""
    try:
        return price_bond(
            bond=request.term_sheet,
            market_data=request.market_data,
            include_cash_flows=request.include_cash_flows,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/batch-price", response_model=BatchPricingResponse)
def price_batch(request: BatchPricingRequest) -> BatchPricingResponse:
    """Price a batch of bonds deterministically."""
    results: list[PricingResult] = []
    try:
        for item in request.items:
            results.append(
                price_bond(
                    bond=item.term_sheet,
                    market_data=item.market_data,
                    include_cash_flows=request.include_cash_flows,
                )
            )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return BatchPricingResponse(results=results, count=len(results))


@app.post("/elasticity/clear", response_model=ElasticityResult)
def elasticity_clear(request: DemandCurveInput) -> ElasticityResult:
    """Run Dutch auction / book-building clearing and demand shock analysis."""
    try:
        return clear_auction(request)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

