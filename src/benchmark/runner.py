"""Multiprocess stress benchmark for the high-precision bond pricing engine."""

from __future__ import annotations

import os
import random
import time
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal

from src.decimal_ctx import configure_decimal_context
from src.models.schemas import (
    AmortizationStep,
    BondTermSheet,
    BondType,
    BusinessDayConvention,
    CouponFrequency,
    DayCountConvention,
    MarketData,
    OptionScheduleItem,
    StepCouponRule,
    StubType,
)
from src.pricing.engine import price_bond


@dataclass(frozen=True)
class BenchmarkSummary:
    """Quantitative throughput and latency metrics for a stress run."""

    total_bonds: int
    workers: int
    elapsed_seconds: float
    throughput_bonds_per_sec: float
    p50_ms: float
    p95_ms: float
    p99_ms: float
    mean_ms: float
    sample_audit_hash: str


def _worker_init() -> None:
    configure_decimal_context()


def _price_chunk(chunk: list[tuple[BondTermSheet, MarketData]]) -> tuple[list[int], str]:
    """Price a chunk of bonds inside a worker process and record per-bond latencies."""
    configure_decimal_context()
    latencies_ns: list[int] = []
    last_hash = ""
    for bond, mkt in chunk:
        t0 = time.perf_counter_ns()
        res = price_bond(bond, mkt, include_cash_flows=False)
        t1 = time.perf_counter_ns()
        latencies_ns.append(t1 - t0)
        last_hash = res.audit_hash
    return latencies_ns, last_hash


def generate_random_workload(
    count: int = 5000,
    seed: int = 42,
) -> list[tuple[BondTermSheet, MarketData]]:
    """Deterministically generate `count` diverse randomized bonds across conventions."""
    rng = random.Random(seed)
    base_val_date = date(2026, 6, 15)

    dccs = list(DayCountConvention)
    bdcs = list(BusinessDayConvention)
    freqs = [
        CouponFrequency.ANNUAL,
        CouponFrequency.SEMI_ANNUAL,
        CouponFrequency.QUARTERLY,
        CouponFrequency.MONTHLY,
    ]

    workload: list[tuple[BondTermSheet, MarketData]] = []

    for idx in range(count):
        tenor_years = rng.randint(1, 15)
        issue_offset_days = rng.randint(30, 720)
        issue_date = base_val_date - timedelta(days=issue_offset_days)
        maturity_date = date(
            base_val_date.year + tenor_years,
            base_val_date.month,
            min(base_val_date.day, 28),
        )
        if maturity_date <= base_val_date:
            maturity_date = base_val_date + timedelta(days=365)

        dcc = dccs[idx % len(dccs)]
        bdc = bdcs[idx % len(bdcs)]
        archetype = idx % 5

        coupon_bps = rng.randint(350, 1150)
        coupon_rate = Decimal(coupon_bps) / Decimal("10000")
        yield_bps = rng.randint(300, 1250)
        flat_yield = Decimal(yield_bps) / Decimal("10000")
        face_value = Decimal("100")

        step_schedule: list[StepCouponRule] = []
        amort_schedule: list[AmortizationStep] = []
        call_schedule: list[OptionScheduleItem] = []

        if archetype == 0:
            bond_type = BondType.FIXED
            freq = freqs[idx % len(freqs)]
        elif archetype == 1:
            bond_type = BondType.ZERO_COUPON
            freq = CouponFrequency.ZERO_COUPON
            coupon_rate = Decimal("0")
        elif archetype == 2:
            bond_type = BondType.STEP_UP
            freq = CouponFrequency.SEMI_ANNUAL
            mid_date = issue_date + (maturity_date - issue_date) // 2
            step_schedule = [
                StepCouponRule(
                    effective_date=mid_date,
                    coupon_rate=coupon_rate + Decimal("0.0100"),
                )
            ]
        elif archetype == 3:
            bond_type = BondType.AMORTIZING
            freq = CouponFrequency.QUARTERLY
            mid_date = issue_date + (maturity_date - issue_date) // 2
            if mid_date <= issue_date:
                mid_date = maturity_date
            amort_schedule = [
                AmortizationStep(payment_date=mid_date, principal_pct=Decimal("0.40")),
                AmortizationStep(payment_date=maturity_date, principal_pct=Decimal("0.60")),
            ]
        else:
            bond_type = BondType.CALLABLE
            freq = CouponFrequency.SEMI_ANNUAL
            call_date = base_val_date + timedelta(days=max(90, (maturity_date - base_val_date).days // 2))
            if call_date < maturity_date:
                call_schedule = [
                    OptionScheduleItem(option_date=call_date, strike_price=Decimal("101.00"))
                ]

        bond = BondTermSheet(
            bond_id=f"STRESS-{idx:05d}",
            bond_type=bond_type,
            face_value=face_value,
            coupon_rate=coupon_rate,
            coupon_frequency=freq,
            issue_date=issue_date,
            maturity_date=maturity_date,
            settlement_date=base_val_date,
            day_count_convention=dcc,
            business_day_convention=bdc,
            stub_type=StubType.AUTO,
            step_schedule=step_schedule,
            amortization_schedule=amort_schedule,
            call_schedule=call_schedule,
            currency="INR",
        )

        # Every 5th bond solves YTM from clean price to benchmark root-finding throughput too
        if idx % 5 == 4:
            clean_px = Decimal(rng.randint(8500, 11200)) / Decimal("100")
            mkt = MarketData(valuation_date=base_val_date, market_clean_price=clean_px)
        else:
            mkt = MarketData(valuation_date=base_val_date, flat_yield=flat_yield)

        workload.append((bond, mkt))

    return workload


def _percentile(sorted_vals: list[float], pct: float) -> float:
    if not sorted_vals:
        return 0.0
    k = (len(sorted_vals) - 1) * pct
    lo = int(k)
    hi = min(lo + 1, len(sorted_vals) - 1)
    frac = k - lo
    return sorted_vals[lo] + frac * (sorted_vals[hi] - sorted_vals[lo])


def run_benchmark(
    count: int = 5000,
    workers: int | None = None,
    seed: int = 42,
) -> BenchmarkSummary:
    """Execute multi-process stress benchmark and collect throughput/latency statistics."""
    worker_count = workers if workers is not None else min(os.cpu_count() or 2, 8)
    worker_count = max(1, worker_count)

    workload = generate_random_workload(count=count, seed=seed)
    chunk_count = min(count, worker_count * 4) if worker_count > 1 else 1
    chunk_size = max(1, (count + chunk_count - 1) // chunk_count)
    chunks = [workload[i : i + chunk_size] for i in range(0, count, chunk_size)]

    latencies_ns: list[int] = []
    last_hash = ""

    t_start = time.perf_counter()
    if worker_count > 1:
        try:
            with ProcessPoolExecutor(max_workers=worker_count, initializer=_worker_init) as pool:
                for chunk_lat, h in pool.map(_price_chunk, chunks):
                    latencies_ns.extend(chunk_lat)
                    last_hash = h
        except (PermissionError, OSError):
            worker_count = 1
            latencies_ns.clear()
            for chunk in chunks:
                chunk_lat, h = _price_chunk(chunk)
                latencies_ns.extend(chunk_lat)
                last_hash = h
    else:
        for chunk in chunks:
            chunk_lat, h = _price_chunk(chunk)
            latencies_ns.extend(chunk_lat)
            last_hash = h
    t_end = time.perf_counter()

    elapsed = max(t_end - t_start, 1e-9)
    latencies_ms = sorted(ns / 1_000_000.0 for ns in latencies_ns)
    mean_ms = sum(latencies_ms) / len(latencies_ms) if latencies_ms else 0.0

    return BenchmarkSummary(
        total_bonds=count,
        workers=worker_count,
        elapsed_seconds=elapsed,
        throughput_bonds_per_sec=count / elapsed,
        p50_ms=_percentile(latencies_ms, 0.50),
        p95_ms=_percentile(latencies_ms, 0.95),
        p99_ms=_percentile(latencies_ms, 0.99),
        mean_ms=mean_ms,
        sample_audit_hash=last_hash,
    )

