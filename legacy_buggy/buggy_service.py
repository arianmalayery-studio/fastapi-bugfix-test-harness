# Preserved pre-fix code (race condition + N+1 queries) for comparison

import sqlite3
import time
from datetime import datetime, timezone
from app.database import counted_queries
from app.schemas import PaymentWebhookPayload


def process_webhook_buggy(
    conn: sqlite3.Connection, payload: PaymentWebhookPayload
) -> dict:
    """
    DEFECT #1 (Race Condition): Non-atomic SELECT-then-INSERT allows concurrent
    duplicate webhooks to pass the existence check and double-credit the order.
    """
    existing = conn.execute(
        "SELECT 1 FROM webhook_events WHERE event_id = ?",
        (payload.event_id,),
    ).fetchone()

    # Simulated network/ORM yield window where concurrent worker slips through
    time.sleep(0.015)

    if existing:
        row = conn.execute(
            "SELECT credited_cents FROM orders WHERE order_id = ?",
            (payload.order_id,),
        ).fetchone()
        return {
            "event_id": payload.event_id,
            "order_id": payload.order_id,
            "status": "DUPLICATE_IGNORED",
            "credited_cents": 0,
            "total_order_credit_cents": row["credited_cents"] if row else 0,
        }

    conn.execute(
        """
        INSERT INTO orders (order_id, customer_email, credited_cents, status)
        VALUES (?, ?, ?, 'PAID')
        ON CONFLICT(order_id) DO UPDATE SET
            credited_cents = credited_cents + excluded.credited_cents,
            status = 'PAID'
        """,
        (payload.order_id, payload.customer_email, payload.amount_cents),
    )
    # Bypassing unique event log or failing mid-flight after crediting
    conn.execute(
        """
        INSERT OR IGNORE INTO webhook_events (event_id, order_id, amount_cents, processed_at)
        VALUES (?, ?, ?, ?)
        """,
        (
            payload.event_id,
            payload.order_id,
            payload.amount_cents,
            datetime.now(timezone.utc).isoformat(),
        ),
    )
    conn.commit()
    row = conn.execute(
        "SELECT credited_cents FROM orders WHERE order_id = ?",
        (payload.order_id,),
    ).fetchone()
    return {
        "event_id": payload.event_id,
        "order_id": payload.order_id,
        "status": "PROCESSED",
        "credited_cents": payload.amount_cents,
        "total_order_credit_cents": row["credited_cents"],
    }


def list_orders_n_plus_one_buggy(conn: sqlite3.Connection) -> tuple[list[dict], int, float]:
    """
    DEFECT #2 (N+1 Query Bottleneck): Executes 1 query for orders + N separate
    queries for each order's line items.
    """
    start = time.perf_counter()
    with counted_queries() as counter:
        order_rows = conn.execute(
            "SELECT order_id, customer_email, credited_cents, status FROM orders ORDER BY order_id"
        ).fetchall()

        results = []
        for order in order_rows:
            item_rows = conn.execute(
                "SELECT sku, quantity, unit_price_cents FROM order_items WHERE order_id = ?",
                (order["order_id"],),
            ).fetchall()
            results.append(
                {
                    "order_id": order["order_id"],
                    "customer_email": order["customer_email"],
                    "credited_cents": order["credited_cents"],
                    "status": order["status"],
                    "items": [dict(i) for i in item_rows],
                }
            )
    elapsed_ms = round((time.perf_counter() - start) * 1000, 3)
    return results, counter.count, elapsed_ms
