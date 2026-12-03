"""FastAPI endpoint integration tests."""

from __future__ import annotations

from fastapi.testclient import TestClient

from src.api.app import app

client = TestClient(app)


def test_health_endpoint() -> None:
    resp = client.get("/health")
    assert resp.status_code == 200
    data = resp.json()
    assert data["status"] == "ok"
    assert data["decimal_precision"] == 28
    assert data["rounding"] == "ROUND_HALF_EVEN"


def test_price_and_batch_price_endpoints() -> None:
    payload = {
        "term_sheet": {
            "bond_id": "API-001",
            "bond_type": "FIXED",
            "face_value": "100",
            "coupon_rate": "0.075",
            "coupon_frequency": "SEMI_ANNUAL",
            "issue_date": "2025-06-15",
            "maturity_date": "2030-06-15",
            "settlement_date": "2026-06-15",
            "day_count_convention": "ACT/ACT_ISMA",
        },
        "market_data": {
            "valuation_date": "2026-06-15",
            "flat_yield": "0.075",
        },
        "include_cash_flows": False,
    }
    resp = client.post("/price", json=payload)
    assert resp.status_code == 200
    body = resp.json()
    assert body["bond_id"] == "API-001"
    assert abs(float(body["clean_price"]) - 100.0) < 1e-10
    assert len(body["audit_hash"]) == 64

    batch_resp = client.post("/batch-price", json={"items": [payload, payload], "include_cash_flows": False})
    assert batch_resp.status_code == 200
    batch_body = batch_resp.json()
    assert batch_body["count"] == 2
    assert batch_body["results"][0]["audit_hash"] == batch_body["results"][1]["audit_hash"]


def test_elasticity_clear_endpoint() -> None:
    payload = {
        "issue_size": "500",
        "model_type": "order_book",
        "bids": [
            {"bidder_id": "A", "price": "102", "quantity": "300"},
            {"bidder_id": "B", "price": "100", "quantity": "400"},
        ],
    }
    resp = client.post("/elasticity/clear", json=payload)
    assert resp.status_code == 200
    data = resp.json()
    assert data["cleared_volume"] == "500"
    assert len(data["shock_impacts"]) == 4

