"""CLI entry point for portfolio pricing, elasticity clearing, and stress benchmarking."""

from __future__ import annotations

import argparse
import json
from decimal import Decimal
from pathlib import Path

from rich.console import Console
from rich.table import Table

from src.analytics.risk import bootstrap_zero_curve, discount_cash_flows_curve
from src.benchmark.runner import run_benchmark
from src.decimal_ctx import configure_decimal_context, quantize_display
from src.elasticity.demand import clear_auction
from src.models.schemas import (
    BondTermSheet,
    DemandCurveInput,
    MarketData,
    YieldCurvePoint,
)
from src.pricing.engine import price_bond
from src.schedule.cashflow import generate_cash_flows

DATA_DIR = Path(__file__).resolve().parent.parent / "data"


def _fmt_dec(val: Decimal | None, places: str = "0.0001") -> str:
    if val is None:
        return "-"
    return f"{quantize_display(val, places)}"


def _fmt_pct(val: Decimal | None) -> str:
    if val is None:
        return "-"
    pct = val * Decimal("100")
    return f"{quantize_display(pct, '0.0001')}%"


def run_portfolio_demo(console: Console) -> None:
    """Price sample Indian & global portfolio plus bootstrapped curve valuation."""
    portfolio_raw = json.loads((DATA_DIR / "sample_portfolio.json").read_text(encoding="utf-8"))
    curve_raw = json.loads((DATA_DIR / "sample_yield_curve.json").read_text(encoding="utf-8"))

    table = Table(title="Sample Fixed-Income Portfolio Valuation (Decimal prec=28, ROUND_HALF_EVEN)")
    table.add_column("Bond ID", style="cyan", no_wrap=True)
    table.add_column("Instrument", style="white")
    table.add_column("Clean Px", justify="right")
    table.add_column("Accrued", justify="right")
    table.add_column("Dirty Px", justify="right")
    table.add_column("YTM", justify="right")
    table.add_column("YTW", justify="right")
    table.add_column("Mod Dur", justify="right")
    table.add_column("Eff Dur", justify="right")
    table.add_column("Convexity", justify="right")
    table.add_column("DV01", justify="right")

    for entry in portfolio_raw["bonds"]:
        bond = BondTermSheet.model_validate(entry["term_sheet"])
        mkt = MarketData.model_validate(entry["market_data"])
        res = price_bond(bond, mkt, include_cash_flows=False)
        table.add_row(
            res.bond_id,
            entry["label"],
            _fmt_dec(res.clean_price, "0.0001"),
            _fmt_dec(res.accrued_interest, "0.0001"),
            _fmt_dec(res.dirty_price, "0.0001"),
            _fmt_pct(res.ytm),
            _fmt_pct(res.ytw),
            _fmt_dec(res.modified_duration, "0.0001"),
            _fmt_dec(res.effective_duration, "0.0001"),
            _fmt_dec(res.convexity, "0.0001"),
            _fmt_dec(res.dv01, "0.0001"),
        )

    # Also price the 7.18% GOI 2033 against the bootstrapped Indian G-Sec Zero Curve
    gsec_entry = portfolio_raw["bonds"][0]
    gsec_bond = BondTermSheet.model_validate(gsec_entry["term_sheet"])
    curve_points = [YieldCurvePoint.model_validate(pt) for pt in curve_raw["points"]]
    curve_mkt = MarketData(
        valuation_date=curve_raw["valuation_date"],
        yield_curve=curve_points,
    )
    curve_res = price_bond(gsec_bond, curve_mkt, include_cash_flows=False)
    table.add_row(
        f"{curve_res.bond_id}*",
        "7.18% GOI 2033 (Bootstrapped G-Sec Curve)",
        _fmt_dec(curve_res.clean_price, "0.0001"),
        _fmt_dec(curve_res.accrued_interest, "0.0001"),
        _fmt_dec(curve_res.dirty_price, "0.0001"),
        _fmt_pct(curve_res.ytm),
        _fmt_pct(curve_res.ytw),
        _fmt_dec(curve_res.modified_duration, "0.0001"),
        _fmt_dec(curve_res.effective_duration, "0.0001"),
        _fmt_dec(curve_res.convexity, "0.0001"),
        _fmt_dec(curve_res.dv01, "0.0001"),
    )

    console.print(table)

    # Bootstrapped Zero-Curve summary
    zero_curve = bootstrap_zero_curve(curve_points)
    cfs = generate_cash_flows(gsec_bond)
    _ = discount_cash_flows_curve(gsec_bond, cfs, gsec_bond.settlement_date, zero_curve)
    curve_table = Table(title="Bootstrapped Indian G-Sec Zero Curve (Log-Linear DF Interpolation)")
    curve_table.add_column("Tenor (Y)", justify="right", style="cyan")
    curve_table.add_column("Discount Factor", justify="right")
    curve_table.add_column("Cont. Zero Rate", justify="right")
    for tenor, df in zero_curve.knots[1:]:
        zr = zero_curve.zero_rate(tenor)
        curve_table.add_row(
            _fmt_dec(tenor, "0.01"),
            _fmt_dec(df, "0.000001"),
            _fmt_pct(zr),
        )
    console.print(curve_table)


def run_elasticity_demo(console: Console) -> None:
    """Run primary/secondary market price elasticity and Dutch auction clearing simulation."""
    demand_raw = json.loads((DATA_DIR / "sample_demand_schedules.json").read_text(encoding="utf-8"))

    for name, payload in demand_raw.items():
        demand_input = DemandCurveInput.model_validate(payload)
        res = clear_auction(demand_input)

        summary = Table(title=f"Auction Clearing & Elasticity: {name}")
        summary.add_column("Metric", style="cyan")
        summary.add_column("Value", justify="right", style="white")
        summary.add_row("Issue Size", _fmt_dec(demand_input.issue_size, "0.01"))
        summary.add_row("Clearing Price", _fmt_dec(res.clearing_price, "0.0001"))
        summary.add_row("Clearing Yield", _fmt_pct(res.clearing_yield))
        summary.add_row("Cleared Volume", _fmt_dec(res.cleared_volume, "0.01"))
        summary.add_row("Oversubscription Ratio", f"{_fmt_dec(res.oversubscription_ratio, '0.0001')}x")
        summary.add_row("Point Price Elasticity (Ed)", _fmt_dec(res.point_price_elasticity, "0.0001"))
        summary.add_row("Arc Price Elasticity", _fmt_dec(res.arc_price_elasticity, "0.0001"))
        summary.add_row("Yield Elasticity (Ey)", _fmt_dec(res.yield_elasticity, "0.0001"))
        summary.add_row("Audit Hash (SHA-256)", res.audit_hash[:16] + "...")
        console.print(summary)

        shock_table = Table(title=f"Demand Shock Stress Impact: {name}")
        shock_table.add_column("Demand Shock", justify="right", style="cyan")
        shock_table.add_column("Clearing Price", justify="right")
        shock_table.add_column("Price Impact", justify="right")
        shock_table.add_column("Price Impact %", justify="right")
        shock_table.add_column("Clearing Yield", justify="right")
        shock_table.add_column("Yield Impact (bps)", justify="right")
        for s in res.shock_impacts:
            shock_table.add_row(
                f"{_fmt_dec(s.shock_pct, '0.0')}%",
                _fmt_dec(s.clearing_price, "0.0001"),
                _fmt_dec(s.price_impact_abs, "0.0001"),
                f"{_fmt_dec(s.price_impact_pct, '0.0001')}%",
                _fmt_pct(s.clearing_yield),
                _fmt_dec(s.yield_impact_bps, "0.01"),
            )
        console.print(shock_table)


def run_benchmark_demo(console: Console, count: int, workers: int | None) -> None:
    """Execute multi-process stress benchmark and print throughput & latency."""
    stats = run_benchmark(count=count, workers=workers)
    bench_table = Table(title=f"High-Throughput Stress Benchmark ({stats.total_bonds:,} Randomized Bonds)")
    bench_table.add_column("Metric", style="cyan")
    bench_table.add_column("Value", justify="right", style="green")
    bench_table.add_row("Total Bonds Priced", f"{stats.total_bonds:,}")
    bench_table.add_row("Worker Processes", f"{stats.workers}")
    bench_table.add_row("Wall-Clock Elapsed", f"{stats.elapsed_seconds:.3f} s")
    bench_table.add_row("Throughput", f"{stats.throughput_bonds_per_sec:,.1f} bonds/sec")
    bench_table.add_row("Mean Per-Bond Latency", f"{stats.mean_ms:.3f} ms")
    bench_table.add_row("p50 Latency", f"{stats.p50_ms:.3f} ms")
    bench_table.add_row("p95 Latency", f"{stats.p95_ms:.3f} ms")
    bench_table.add_row("p99 Latency", f"{stats.p99_ms:.3f} ms")
    bench_table.add_row("Sample Audit Hash", stats.sample_audit_hash[:16] + "...")
    console.print(bench_table)


def main() -> None:
    configure_decimal_context()
    parser = argparse.ArgumentParser(
        description="Yubi High-Precision Fixed-Income Bond Pricing & Elasticity Engine"
    )
    parser.add_argument("--portfolio", action="store_true", help="Run sample portfolio valuation")
    parser.add_argument("--elasticity", action="store_true", help="Run elasticity & auction clearing")
    parser.add_argument(
        "--benchmark",
        action="store_true",
        help="Run end-to-end sample portfolio, elasticity clearing, and 5,000-bond benchmark",
    )
    parser.add_argument(
        "--benchmark-only",
        action="store_true",
        help="Run only the randomized stress benchmark",
    )
    parser.add_argument("--count", type=int, default=5000, help="Number of bonds for benchmark")
    parser.add_argument("--workers", type=int, default=None, help="Worker processes for benchmark")
    args = parser.parse_args()

    console = Console(width=136)

    run_all = not (args.portfolio or args.elasticity or args.benchmark_only) or args.benchmark
    if args.benchmark_only:
        run_benchmark_demo(console, count=args.count, workers=args.workers)
        return

    if run_all or args.portfolio:
        run_portfolio_demo(console)
    if run_all or args.elasticity:
        run_elasticity_demo(console)
    if run_all:
        run_benchmark_demo(console, count=args.count, workers=args.workers)


if __name__ == "__main__":
    main()

