# Fast API routes, OpenAPI /docs, & benchmark endpoint

import sqlite3
import threading
import time
from datetime import datetime, timezone
from app.database import counted_queries
from app.schemas import OrderItemOut, OrderOut, PaymentWebhookPayload, WebhookReceipt

_write_lock = threading.Lock()


def process_webhook_atomic(
    conn: sqlite3.Connection, payload: PaymentWebhookPayload
) -> WebhookReceipt:
    """
    FIX #1: Atomic transaction + UNIQUE(event_id) constraint guarantees exactly-once
    crediting even under simultaneous duplicate webhook deliveries.
    """
    now_iso = datetime.now(timezone.utc).isoformat()
    with _write_lock:
        try:
            with conn:
                conn.execute(
                    """
                    INSERT INTO webhook_events (event_id, order_id, amount_cents, processed_at)
                    VALUES (?, ?, ?, ?)
                    """,
                    (payload.event_id, payload.order_id, payload.amount_cents, now_iso),
                )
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
            row = conn.execute(
                "SELECT credited_cents FROM orders WHERE order_id = ?",
                (payload.order_id,),
            ).fetchone()
            return WebhookReceipt(
                event_id=payload.event_id,
                order_id=payload.order_id,
                status="PROCESSED",
                credited_cents=payload.amount_cents,
                total_order_credit_cents=row["credited_cents"],
            )
        except sqlite3.IntegrityError:
            row = conn.execute(
                "SELECT credited_cents FROM orders WHERE order_id = ?",
                (payload.order_id,),
            ).fetchone()
            return WebhookReceipt(
                event_id=payload.event_id,
                order_id=payload.order_id,
                status="DUPLICATE_IGNORED",
                credited_cents=0,
                total_order_credit_cents=row["credited_cents"] if row else 0,
            )


def list_orders_optimized(
    conn: sqlite3.Connection,
) -> tuple[list[OrderOut], int, float]:
    """
    FIX #2: Single LEFT JOIN eliminates the N+1 query bottleneck (O(1) SQL round-trips).
    """
    start = time.perf_counter()
    with counted_queries() as counter:
        rows = conn.execute(
            """
            SELECT
                o.order_id,
                o.customer_email,
                o.credited_cents,
                o.status,
                i.sku,
                i.quantity,
                i.unit_price_cents
            FROM orders o
            LEFT JOIN order_items i ON o.order_id = i.order_id
            ORDER BY o.order_id, i.id
            """
        ).fetchall()

        orders_map: dict[str, OrderOut] = {}
        for row in rows:
            oid = row["order_id"]
            if oid not in orders_map:
                orders_map[oid] = OrderOut(
                    order_id=oid,
                    customer_email=row["customer_email"],
                    credited_cents=row["credited_cents"],
                    status=row["status"],
                    items=[],
                )
            if row["sku"] is not None:
                orders_map[oid].items.append(
                    OrderItemOut(
                        sku=row["sku"],
                        quantity=row["quantity"],
                        unit_price_cents=row["unit_price_cents"],
                    )
                )

    elapsed_ms = round((time.perf_counter() - start) * 1000, 3)
    return list(orders_map.values()), counter.count, elapsed_ms
