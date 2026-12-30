# Pydantic v2 request/response models

from typing import Literal
from pydantic import BaseModel, Field


class PaymentWebhookPayload(BaseModel):
    event_id: str = Field(..., min_length=4, examples=["evt_stripe_99281a"])
    order_id: str = Field(..., min_length=3, examples=["ord_1001"])
    customer_email: str = Field(..., examples=["buyer@example.com"])
    amount_cents: int = Field(..., gt=0, examples=[12000])


class WebhookReceipt(BaseModel):
    event_id: str
    order_id: str
    status: Literal["PROCESSED", "DUPLICATE_IGNORED"]
    credited_cents: int
    total_order_credit_cents: int


class OrderItemOut(BaseModel):
    sku: str
    quantity: int
    unit_price_cents: int


class OrderOut(BaseModel):
    order_id: str
    customer_email: str
    credited_cents: int
    status: str
    items: list[OrderItemOut]


class OrderListBenchmarkResponse(BaseModel):
    order_count: int
    sql_queries_executed: int
    elapsed_ms: float
    orders: list[OrderOut]
