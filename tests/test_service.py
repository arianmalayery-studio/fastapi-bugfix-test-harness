from concurrent.futures import ThreadPoolExecutor
import pytest
from fastapi.testclient import TestClient

from app.database import init_db
from app.main import app
from app.schemas import PaymentWebhookPayload
from app.service import list_orders_optimized, process_webhook_atomic
from legacy_buggy.buggy_service import (
    list_orders_n_plus_one_buggy,
    process_webhook_buggy,
)


@pytest.fixture
def temp_db(tmp_path):
    db_file = tmp_path / "test_orders.db"
    conn = init_db(str(db_file))
    yield conn
    conn.close()


def test_legacy_buggy_reproduces_double_charge_and_n_plus_one(tmp_path):
    """Documents the exact pre-fix production failures before applying the patch."""
    db_file = str(tmp_path / "race_test.db")
    seed_conn = init_db(db_file)
    seed_conn.close()

    payload = PaymentWebhookPayload(
        event_id="evt_race_001",
        order_id="ord_race_001",
        customer_email="buyer@client.com",
        amount_cents=10000,
    )

    def worker(_):
        c = init_db(db_file)
        try:
            return process_webhook_buggy(c, payload)
        finally:
            c.close()

    with ThreadPoolExecutor(max_workers=4) as pool:
        _ = list(pool.map(worker, range(4)))

    verify_conn = init_db(db_file)
    row = verify_conn.execute(
        "SELECT credited_cents FROM orders WHERE order_id = 'ord_race_001'"
    ).fetchone()
    # Buggy implementation double/quadruple-credits the customer!
    assert row["credited_cents"] > 10000

    # Seed 25 orders to demonstrate N+1 query explosion (1 + 25 = 26 queries)
    with verify_conn:
        for i in range(25):
            oid = f"ord_n1_{i:03d}"
            verify_conn.execute(
                "INSERT INTO orders (order_id, customer_email, credited_cents, status) VALUES (?, ?, 5000, 'PAID')",
                (oid, f"user{i}@example.com"),
            )
            verify_conn.execute(
                "INSERT INTO order_items (order_id, sku, quantity, unit_price_cents) VALUES (?, 'SKU-1', 1, 5000)",
                (oid,),
            )

    _, buggy_query_count, _ = list_orders_n_plus_one_buggy(verify_conn)
    verify_conn.close()
    assert buggy_query_count == 27  # 1 orders SELECT + 26 item SELECTs


def test_fixed_atomic_webhook_blocks_concurrent_duplicates(temp_db):
    """Verifies Fix #1: 10 concurrent identical webhooks credit the order strictly ONCE."""
    payload = PaymentWebhookPayload(
        event_id="evt_atomic_999",
        order_id="ord_atomic_999",
        customer_email="vip@client.com",
        amount_cents=15000,
    )

    with ThreadPoolExecutor(max_workers=10) as pool:
        futures = [pool.submit(process_webhook_atomic, temp_db, payload) for _ in range(10)]
        receipts = [f.result() for f in futures]

    processed = [r for r in receipts if r.status == "PROCESSED"]
    ignored = [r for r in receipts if r.status == "DUPLICATE_IGNORED"]

    assert len(processed) == 1
    assert len(ignored) == 9
    assert all(r.total_order_credit_cents == 15000 for r in receipts)


def test_fixed_single_join_eliminates_n_plus_one_queries(temp_db):
    """Verifies Fix #2: 50 orders with line items load in exactly 1 SQL query."""
    with temp_db:
        for i in range(50):
            oid = f"ord_fast_{i:03d}"
            temp_db.execute(
                "INSERT INTO orders (order_id, customer_email, credited_cents, status) VALUES (?, ?, 9500, 'PAID')",
                (oid, f"buyer{i}@example.com"),
            )
            temp_db.execute(
                "INSERT INTO order_items (order_id, sku, quantity, unit_price_cents) VALUES (?, 'BUGFIX-95', 1, 9500)",
                (oid,),
            )

    orders, query_count, _ = list_orders_optimized(temp_db)
    assert len(orders) == 50
    assert query_count == 1
    assert orders[0].items[0].sku == "BUGFIX-95"


def test_fastapi_endpoints_end_to_end(temp_db, monkeypatch):
    """Covers FastAPI routes, Swagger health check, and benchmark comparison endpoint."""
    import app.main as main_module

    monkeypatch.setattr(main_module, "db_conn", temp_db)

    with TestClient(app) as client:
        health = client.get("/health")
        assert health.status_code == 200
        assert health.json()["status"] == "healthy"

        webhook_body = {
            "event_id": "evt_api_101",
            "order_id": "ord_api_101",
            "customer_email": "ops@startup.io",
            "amount_cents": 9500,
        }
        first = client.post("/api/v1/webhooks/payment", json=webhook_body)
        assert first.status_code == 200
        assert first.json()["status"] == "PROCESSED"

        second = client.post("/api/v1/webhooks/payment", json=webhook_body)
        assert second.status_code == 200
        assert second.json()["status"] == "DUPLICATE_IGNORED"
        assert second.json()["total_order_credit_cents"] == 9500

        bench = client.get("/api/v1/orders/legacy-benchmark")
        assert bench.status_code == 200
        data = bench.json()
        assert data["after_fix"]["sql_queries_executed"] == 1
        assert data["before_fix"]["sql_queries_executed"] > 50

        orders_resp = client.get("/api/v1/orders")
        assert orders_resp.status_code == 200
        assert orders_resp.json()["sql_queries_executed"] == 1
