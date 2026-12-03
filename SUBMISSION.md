**Submission Header:** Problem 1 – High-Precision Bond Pricing Engine  
**Candidate Name:** Vibhav Sharma  
**Institution & Roll Identifier:** Vellore Institute of Technology | 23BPS1158  
**GitHub Repository Link:** https://github.com/Vibhav-Sharma/yubi-challenge-1  
**Target Commit Hash:** `bfac1e7915d47de84fbb9030b136710e85bc2053`

---

## 1. Problem Definition

Fixed-income valuation pipelines often break under IEEE-754 floating-point drift, inconsistent day-count/stub conventions, unstable solvers on distressed or short-dated bonds, and ad-hoc auction clearing. This problem requires a deterministic, high-throughput bond pricing and clearing engine handling complex term sheets, zero-curve bootstrapping, risk sensitivities, and demand elasticity with provable mathematical invariants.

## 2. Solution Approach with usecase

**User Workflow:**
1. Submit a `BondTermSheet` and `MarketData` payload (or batch) via CLI (`src/cli.py`) or FastAPI (`POST /price`, `POST /batch-price`).
2. Inputs validate into Pydantic v2 `Decimal` schemas, apply Indian holiday/roll calendars, and generate exact cash-flow schedules.
3. Valuation runs against flat yields, bootstrapped par curves, or market clean prices, returning clean/dirty/accrued prices, YTM/YTC/YTW, duration/convexity/DV01/PV01, and a SHA-256 `audit_hash`.
4. Issuers invoke `POST /elasticity/clear` with `DemandCurveInput` to compute Dutch auction clearing price/yield, elasticity metrics, and $\pm 10\%/\pm 25\%$ shock impacts.

**Decision Trade-Off:** Enforced pure `decimal.Decimal` (`prec=28, ROUND_HALF_EVEN`) over `float64` or fixed `int64` cents. While slower than `float64`, `Decimal` eliminates binary representation drift and scales uniformly across currencies and fractional accruals.

## 3. User Interface Design wherever applicable

- **Rich Terminal Dashboard (`src/cli.py`)**: Formatted tables for portfolio valuation, bootstrapped Indian G-Sec zero-curve knots, auction clearing summaries, demand-shock matrices, and benchmark latency percentiles.
- **FastAPI REST & Swagger UI (`src/api/app.py`)**: Interactive `/docs` UI plus `/health`, `/price`, `/batch-price`, and `/elasticity/clear` JSON endpoints.

## 4. System Architecture & Technical Approach

- **Zero-Float Core (`src/decimal_ctx.py`)**: Isolated `localcontext(prec=28, rounding=ROUND_HALF_EVEN)` using `Decimal.exp`, `ln`, and `pow`.
- **Conventions & Schedules (`src/conventions/day_count.py`, `src/schedule/cashflow.py`)**: Implements `ACT/ACT_ISMA` (ICMA Rule 251 notional-period stub splitting), `ACT/365F`, `ACT/360`, `30/360_US` (SIA end-of-Feb rules), and `30E/360`, with EOM-preserving date stepping, pro-rata mid-period step coupons, and amortizing principal tracking.
- **Solvers & Bootstrapping (`src/analytics/risk.py`, `src/pricing/engine.py`)**: Safeguarded Newton-Raphson with automatic Brent fallback (adaptive brackets from `-f+1e-8` to `>1000%`, tolerance `1e-18`). Par-yield curves bootstrap sequentially via Brent's method using log-linear discount factor interpolation, supporting sparse/irregular tenors.
- **Elasticity (`src/elasticity/demand.py`)**: Closed-form inversion for $Q = A \cdot P^{E_d}$ and descending cumulative-bid interpolation for piecewise-linear order books.

## 5. Invariants, Concurrency & Edge Conditions

**Guaranteed Invariants (`tests/test_invariants.py`, `tests/test_conventions.py`):**
- AST static check proving zero `float` literals, `float()` casts, or `math` imports in the financial kernel.
- Round-trip parity `abs(price(ytm(P)) - P) < 1e-7` (`-15%` to `+150%` yields).
- Bit-exact accounting identity `dirty_price == clean_price + accrued_interest`.
- Par bond theorem (`clean_price == face_value` on coupon dates when `ytm == coupon_rate`).
- Strict inverse yield-price monotonicity, positive convexity, `YTW <= YTM`, `cleared_volume <= issue_size`, shock monotonicity, and identical SHA-256 hashes across shuffled batches.

**Concurrency & Edge Cases:** Stateless `ProcessPoolExecutor` workers configure isolated `Decimal` contexts. Tested edges: `Feb 29` leap years, coupon-date settlement, 1-day-to-maturity, zero-coupon, negative yields, `500%` yields, and callable/puttable duration compression.

## 6. Empirical Benchmarks & Performance Metrics

**Environment:** Python 3.11.9, Windows 11, 8 worker processes, 5,000 seeded randomized bonds (Fixed, Zero-Coupon, Step-Up, Amortizing, Callable across all 5 day-counts; 20% solving YTM).
- **Test Suite (`pytest -v`)**: `33/33` passed in `12.18 s` (`0` warnings).
- **5,000-Bond Benchmark (`python -m src.cli --benchmark-only`)**: `8.204 s` elapsed, **`609.5 bonds/sec`**, mean **`9.202 ms`**, `p50 = 6.770 ms`, `p95 = 25.330 ms`, `p99 = 40.759 ms`.

## 7. Trade-Off Analysis & Scalability Limits

- **Trade-Offs:** Pydantic validation and canonical SHA-256 hashing trade ~1–2 ms/bond for schema safety and cryptographic auditability. Static OAS=0 option capping computes callable/puttable Effective Duration deterministically without Monte Carlo variance, omitting volatility-smile time value.
- **10x Scale Bottlenecks & Remediation:** At 50,000+ bonds, `ProcessPoolExecutor` pickling, repeated cash-flow schedule generation, and per-call `localcontext()` allocation bottleneck throughput. Remediation: memoize schedule boundaries, port cash-flow discounting to Rust/PyO3 (`rust_decimal`), and stream via Arrow IPC / gRPC.

## 8. AI Assistance Audit Log (Mandatory)

- **Tools Used:** Antigravity (Google Gemini) for scaffolding, implementation, and Hypothesis tests.
- **Documented AI Bug & Fix:** Initially `price_from_yield` computed `clean = dirty_raw - accrued_raw` at full 28-digit precision. Hypothesis caught a `1-ULP` (`5e-28`) failure of `dirty == clean + accrued` when `dirty` (`3765.30...`, 24 fractional digits) and `accrued` (`181.0054...`, 25 fractional digits) had mismatched exponents, causing `(dirty - accrued) + accrued` to round differently at digit 28. **Fix:** Added scale-invariant `_accounting_quantum` (`Decimal.adjusted() - 22`, clamped at `<= -16`) in `src/pricing/engine.py` so `accrued` and `clean` share a grid within `<= 23` significant digits and `dirty = clean + accrued` is lossless.
