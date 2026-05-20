# OrderBuddy Assessment: NestJS → FastAPI Migration

## Overview

This repository contains the deliverables for migrating the OrderBuddy `POST /checkout` endpoint from NestJS/TypeScript to FastAPI/Python.

## Repository Structure

```
orderbuddy-assessment/
├── checkout_service/          # Part 1: The Migration
│   ├── app/
│   │   ├── main.py            # FastAPI application entry point
│   │   ├── core/
│   │   │   ├── config.py      # Pydantic Settings (env-based config)
│   │   │   └── dependencies.py # DI layer (FastAPI Depends)
│   │   ├── db/
│   │   │   ├── collections.py # Collection name constants
│   │   │   └── session.py     # Motor async MongoDB connection
│   │   ├── models/
│   │   │   ├── checkout.py    # Pydantic request/response models
│   │   │   └── menu.py        # Internal menu models for validation
│   │   ├── routers/
│   │   │   └── order_app.py   # POST /order-app/checkout route
│   │   └── services/
│   │       ├── checkout_service.py  # Core business logic + validation
│   │       └── payment_gateway.py   # Retry + Circuit Breaker (Tenacity)
│   ├── tests/
│   │   └── test_checkout.py   # Unit tests with DI mocking
│   ├── benchmark.py           # Latency comparison script
│   ├── Dockerfile             # Production container
│   ├── requirements.txt       # Pinned dependencies
│   └── .env.example           # Environment variable template
│
└── MIGRATION_STRATEGY.md      # Part 2: Architectural Audit
```

## Part 1: Running the Migrated Service

### Prerequisites

- Python 3.12+
- MongoDB running locally (or set `DB_CONN_STRING` in `.env`)

### Setup

```bash
cd checkout_service
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env  # Edit with your MongoDB connection string
```

### Run

```bash
uvicorn app.main:app --reload --port 8000
```

### Test

```bash
pytest tests/ -v
```

### API Documentation

Once running, visit:
- Swagger UI: http://localhost:8000/docs
- ReDoc: http://localhost:8000/redoc

### Sample Request

```bash
curl -X POST http://localhost:8000/order-app/checkout \
  -H "Content-Type: application/json" \
  -d '{
    "originId": "origin-001",
    "menuId": "6650a1b2c3d4e5f6a7b8c9d0",
    "items": [
      {
        "menuItemId": "item-burger-01",
        "quantity": 2,
        "modifiers": [],
        "variants": []
      }
    ],
    "paymentMethod": "wallet",
    "customerInfo": {
      "name": "John Doe",
      "phone": "+1234567890"
    }
  }'
```

## Part 2: Architectural Audit

See [MIGRATION_STRATEGY.md](./MIGRATION_STRATEGY.md) for the full technical document addressing:

1. **DI Container Mapping** — FastAPI `Depends` vs NestJS IoC
2. **The GIL vs Event Loop** — Impact on AI features + mitigation
3. **PWA Real-Time Sync** — WebSocket scalability comparison
4. **AI Latency & Cancellation** — `asyncio.wait_for` + cooperative cancellation

## Benchmarking

```bash
# Start both services, then:
python checkout_service/benchmark.py \
  --nestjs-url http://localhost:3000 \
  --fastapi-url http://localhost:8000 \
  --requests 200 \
  --concurrency 20
```

## Key Design Decisions

| Decision | Rationale |
|----------|-----------|
| Pydantic v2 models with aliases | Exact JSON field name parity with NestJS Swagger spec |
| Motor (async MongoDB driver) | Non-blocking DB access; drop-in for mongoose patterns |
| Tenacity for retry/circuit-breaker | Battle-tested; cleaner than manual retry loops |
| `lru_cache` for singleton services | Payment gateway keeps circuit-breaker state across requests |
| `dependency_overrides` for testing | Same testability as NestJS `overrideProvider()` |
