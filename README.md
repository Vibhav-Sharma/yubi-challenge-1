# Yubi Challenge 1 — High-Precision Bond Pricing Engine

Production-grade, deterministic fixed-income valuation, yield-curve bootstrapping, risk analytics, and demand-elasticity auction clearing engine built with **28-digit fixed-point `Decimal` (`ROUND_HALF_EVEN`)** arithmetic and **zero IEEE-754 floating-point math** inside the financial kernel.

---

## Architecture

```mermaid
flowchart LR
    API["FastAPI / CLI<br/>(src/api/app.py, src/cli.py)"] --> Models["Pydantic v2 Decimal Schemas<br/>(src/models/schemas.py)"]
    Models --> Conv["Day-Count & Business-Day Rules<br/>(src/conventions/day_count.py)"]
    Conv --> Sched["Cash-Flow Schedule Engine<br/>(src/schedule/cashflow.py)"]
    Sched --> Price["Pricing & Yield Solvers<br/>(src/pricing/engine.py)"]
    Sched --> Risk["Risk & Zero-Curve Bootstrap<br/>(src/analytics/risk.py)"]
    Price <--> Risk
    Price --> Elas["Elasticity & Auction Clearing<br/>(src/elasticity/demand.py)"]
    Price --> Bench["Multiprocess Stress Runner<br/>(src/benchmark/runner.py)"]
    Price --> Hash["SHA-256 Audit Hash"]
```

### Core Capabilities

- **Zero-Float Financial Kernel (`prec=28, ROUND_HALF_EVEN`)**: All day-count fractions, cash-flow accruals, discounting, root-finding, bootstrapping, and elasticity calculations use `decimal.Decimal` (enforced via AST static audit in `tests/test_conventions.py`).
- **Day-Count & Calendar Conventions**: `ACT/ACT (ISMA)` (including notional-period stub splitting), `ACT/365F`, `ACT/360`, `30/360 (US)`, `30E/360` (Eurobond / Indian G-Sec), plus `UNADJUSTED`, `FOLLOWING`, `MODIFIED_FOLLOWING`, `PRECEDING` with Indian market holidays.
- **Cash-Flow Engine**: Annual, Semi-Annual, Quarterly, Monthly, and Zero-Coupon schedules; Short/Long First & Last stubs; Step-up/Step-down coupons (including mid-period steps); Amortizing principal schedules; Callable/Puttable exercise schedules.
- **Solvers & Curve Bootstrapping**: Safeguarded Newton-Raphson with automatic Brent fallback for YTM, YTC, and YTW across extreme yields (`-15%` to `+500%+`); Par-yield zero-curve bootstrapping with log-linear discount factor interpolation.
- **Risk Analytics**: Macaulay Duration, Modified Duration, Effective Duration (finite-difference bump-and-reprice for callable/puttable bonds), Convexity, DV01, and PV01.
- **Elasticity & Clearing Engine**: Constant-elasticity ($Q = A \cdot P^{E_d}$) and piecewise-linear institutional order-book Dutch auction clearing with point/arc/yield elasticity and $\pm 10\%$ / $\pm 25\%$ demand shock scenarios.
- **Auditability**: Canonical SHA-256 hash over `(input_json, output_json)` for bit-exact reproducibility across shuffled batches.

---

## One-Command Execution

### Using Docker (Recommended)

```bash
docker build -t yubi-bond-engine . && docker run --rm yubi-bond-engine
```

### Using Make

```bash
make install   # Install strictly pinned dependencies
make run       # Runs full pytest suite + portfolio + elasticity + 5,000-bond benchmark
```

### Direct CLI Options

```bash
python -m pytest -v
python -m src.cli --benchmark       # End-to-end portfolio, elasticity & 5,000-bond benchmark
python -m src.cli --portfolio       # Sample Indian & global bond portfolio valuation
python -m src.cli --elasticity      # Demand elasticity & Dutch auction clearing demo
```

---

## FastAPI Live Demo

Start the REST service:

```bash
make api
# or: uvicorn src.api.app:app --host 0.0.0.0 --port 8000
```

Endpoints:
- `GET /health` — Engine status, precision (`28`), and rounding mode (`ROUND_HALF_EVEN`).
- `POST /price` — Price a single `BondTermSheet` against `MarketData`.
- `POST /batch-price` — Deterministically price a batch of bonds.
- `POST /elasticity/clear` — Clear a constant-elasticity or institutional order-book auction.

Example request:

```bash
curl -X POST http://localhost:8000/price \
  -H "Content-Type: application/json" \
  -d '{
    "term_sheet": {
      "bond_id": "IN0020230085",
      "bond_type": "FIXED",
      "face_value": "100",
      "coupon_rate": "0.0718",
      "coupon_frequency": "SEMI_ANNUAL",
      "issue_date": "2023-08-14",
      "maturity_date": "2033-08-14",
      "settlement_date": "2026-06-15",
      "day_count_convention": "30E/360"
    },
    "market_data": {
      "valuation_date": "2026-06-15",
      "flat_yield": "0.0695"
    }
  }'
```

