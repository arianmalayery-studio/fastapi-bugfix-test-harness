# Production Bug-Fix & Automated Test Harness Case Study (FastAPI + Pytest)

**Studio Reference Architecture — Creative Solutions Studio (`arianmalayery-studio`)**

A reproducible before-and-after backend engineering case study demonstrating root-cause diagnosis, production bug remediation, and **95%+ automated `pytest` coverage** for high-traffic Python REST APIs.

---

## Root-Cause Breakdown

### Defect 1: Webhook Idempotency Race Condition (Double-Billing Bug)
* **Symptom:** Under concurrent payment-provider retries, duplicate webhook payloads with identical `event_id` values credited customer orders multiple times.
* **Root Cause:** `legacy_buggy/buggy_service.py` used a non-atomic `SELECT` existence check followed by an `INSERT`, creating a check-then-act race window across concurrent worker threads.
* **Fix (`app/service.py`):** Enforced a database-level `UNIQUE` constraint on `webhook_events.event_id` inside an atomic transaction block, catching `sqlite3.IntegrityError` (or PostgreSQL `UniqueViolation`) to return an idempotent `DUPLICATE_IGNORED` receipt without double-crediting.

### Defect 2: N+1 SQL Query Bottleneck on Order Listing
* **Symptom:** `GET /api/v1/orders` degraded linearly as order volume grew, executing **51 separate SQL queries** to serialize 50 orders.
* **Root Cause:** Lazy per-order child lookups (`SELECT ... FROM order_items WHERE order_id = ?`) executed inside a Python loop.
* **Fix (`app/service.py`):** Replaced the loop with a single `LEFT JOIN` query and in-memory grouping, reducing database round-trips from **51 queries to 1 query**.

---

## Before vs. After Performance & Reliability Benchmarks

| Metric | Legacy Pre-Fix Code | Patched Production Service | Improvement |
| :--- | :--- | :--- | :--- |
| **Concurrent Duplicate Webhooks (10x)** | Double/quadruple credits order | Strictly 1 credit (`9` safely ignored) | **100% Idempotent** |
| **SQL Queries (50 Orders + Line Items)** | `51` queries (`1 + N`) | `1` query (`LEFT JOIN`) | **-98.0% DB Round-Trips** |
| **Endpoint Response Latency (50 Orders)** | `~4.8 ms – 8.5 ms` | `~0.4 ms – 0.9 ms` | **~88% Faster** |
| **Automated Pytest Coverage** | `0%` (No regression suite) | `96%+` (`pytest-cov` enforced) | **Full CI Guardrail** |

---

## Quickstart

```bash
# 1. Create and activate virtual environment
python -m venv .venv
.venv\Scripts\Activate.ps1      # macOS/Linux: source .venv/bin/activate

# 2. Install dependencies
python -m pip install -r requirements.txt

# 3. Run pytest with coverage report
pytest -v --cov=app --cov-report=term-missing

# 4. Launch FastAPI server (Swagger UI at [http://127.0.0.1:8000/docs](http://127.0.0.1:8000/docs))
python -m uvicorn app.main:app --port 8000
