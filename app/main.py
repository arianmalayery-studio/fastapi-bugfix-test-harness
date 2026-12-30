# FastAPI routes, OpenAPI /docs, & benchmark endpoint

from fastapi import FastAPI
from app.database import init_db
from app.schemas import (
    OrderListBenchmarkResponse,
    PaymentWebhookPayload,
    WebhookReceipt,
)
from app.service import list_orders_optimized, process_webhook_atomic
from legacy_buggy.buggy_service import list_orders_n_plus_one_buggy

app = FastAPI(
    title="Production Bug-Fix & Test Harness Case Study",
    description="Atomic Webhook Idempotency + N+1 Query Elimination (FastAPI + Pytest)",
    version="1.0.0",
)

db_conn = init_db()


@app.get("/health")
def health_check():
    return {"status": "healthy", "service": "fastapi-bugfix-test-harness"}


@app.post("/api/v1/webhooks/payment", response_model=WebhookReceipt)
def ingest_payment_webhook(payload: PaymentWebhookPayload):
    return process_webhook_atomic(db_conn, payload)


@app.get("/api/v1/orders", response_model=OrderListBenchmarkResponse)
def get_orders_fixed():
    orders, sql_count, elapsed_ms = list_orders_optimized(db_conn)
    return OrderListBenchmarkResponse(
        order_count=len(orders),
        sql_queries_executed=sql_count,
        elapsed_ms=elapsed_ms,
        orders=orders,
    )


@app.get("/api/v1/orders/legacy-benchmark")
def compare_before_and_after():
    """Seeds 50 sample orders (if fewer than 50 exist) and compares legacy N+1 vs. fixed JOIN query counts."""
    existing = db_conn.execute("SELECT COUNT(*) AS c FROM orders").fetchone()["c"]
    if existing < 50:
        with db_conn:
            for idx in range(1, 51):
                oid = f"ord_{idx:04d}"
                db_conn.execute(
                    "INSERT OR IGNORE INTO orders (order_id, customer_email, credited_cents, status) VALUES (?, ?, ?, 'PAID')",
                    (oid, f"client{idx}@example.com", 9500),
                )
                db_conn.execute(
                    "INSERT OR IGNORE INTO order_items (order_id, sku, quantity, unit_price_cents) VALUES (?, ?, ?, ?)",
                    (oid, "FASTAPI-AUDIT-PKG", 1, 9500),
                )

    before_orders, before_queries, before_ms = list_orders_n_plus_one_buggy(db_conn)
    _, after_queries, after_ms = list_orders_optimized(db_conn)

    return {
        "orders_evaluated": len(before_orders),
        "before_fix": {
            "pattern": "N+1 lazy loop",
            "sql_queries_executed": before_queries,
            "elapsed_ms": before_ms,
        },
        "after_fix": {
            "pattern": "Single LEFT JOIN",
            "sql_queries_executed": after_queries,
            "elapsed_ms": after_ms,
        },
        "query_reduction_pct": round(((before_queries - after_queries) / before_queries) * 100, 1),
    }
