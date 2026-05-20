# Migration Strategy Document: NestJS → FastAPI

## Executive Summary

This document addresses the four architectural questions posed for migrating the OrderBuddy checkout service from NestJS/TypeScript to FastAPI/Python. It covers dependency injection mapping, GIL implications for AI features, WebSocket scalability for real-time order tracking, and AI latency/cancellation strategies.

---

## 1. DI Container Mapping

### NestJS Approach (Current)

NestJS uses a centralized IoC (Inversion of Control) container with decorator-based registration:

```typescript
@Module({
  imports: [EventsModule, WebPushModule],
  providers: [OrderAppService],
  controllers: [OrderAppController],
  exports: [OrderAppService],
})
export class OrderAppModule {}
```

Services are injected via constructor injection:

```typescript
@Injectable()
export class OrderAppService {
  constructor(@InjectConnection() private readonly db: Db) {}
}
```

### FastAPI Approach (Migrated)

FastAPI provides a lightweight, functional DI system via `Depends()` that achieves the same testability without a heavyweight container:

```python
# dependencies.py — the "module" equivalent
from functools import lru_cache

@lru_cache
def get_payment_gateway() -> PaymentGatewayService:
    """Singleton — maintains circuit breaker state across requests."""
    return PaymentGatewayService(get_settings())

def get_checkout_service(
    db: AsyncIOMotorDatabase = Depends(get_database),
    payment_gateway: PaymentGatewayService = Depends(get_payment_gateway),
) -> CheckoutService:
    return CheckoutService(db=db, payment_gateway=payment_gateway)
```

```python
# Router — analogous to NestJS controller
@router.post("/checkout")
async def checkout(
    dto: CheckoutFormDto,
    service: CheckoutService = Depends(get_checkout_service),
) -> OrderConfirmationDto:
    return await service.checkout(dto)
```

### Testability Comparison

| Aspect | NestJS | FastAPI |
|--------|--------|---------|
| Mock injection | `Test.createTestingModule().overrideProvider()` | `app.dependency_overrides[dep] = mock_factory` |
| Scope control | `@Injectable({ scope: Scope.REQUEST })` | Fresh factory per request (default) or `@lru_cache` for singletons |
| Lazy init | Module lazy-loading | `lru_cache` + lifespan events |
| Third-party alt | — | `dependency-injector` library for complex graphs |

**Key Decision**: For OrderBuddy's service complexity (~15 services), FastAPI's built-in `Depends` is sufficient. We'd only adopt `dependency-injector` if the service count exceeds 40+ with deep nesting.

### Testing Example

```python
def test_checkout_with_mock_payment():
    mock_gateway = MagicMock(spec=PaymentGatewayService)
    mock_gateway.charge = AsyncMock(return_value=PaymentResult(status=PaymentStatus.SUCCESS))

    app.dependency_overrides[get_checkout_service] = lambda: CheckoutService(
        db=mock_db, payment_gateway=mock_gateway
    )
    # ... test proceeds with injected mocks
    app.dependency_overrides.clear()
```

---

## 2. The GIL vs. Event Loop: AI-Native Features

### The Core Difference

| | Node.js (NestJS) | Python (FastAPI) |
|---|---|---|
| Concurrency model | Single-threaded event loop | Single-threaded event loop (asyncio) + GIL |
| I/O-bound tasks | Non-blocking via libuv | Non-blocking via asyncio |
| CPU-bound tasks | Offload to worker threads/child processes | GIL blocks — must use `run_in_executor` or multiprocessing |

### Impact on AI-Native Features

OrderBuddy's AI features (from `AiService`):
1. **Translation** — calls OpenAI API (I/O-bound) ✅ asyncio handles this natively
2. **Working hours extraction** — calls OpenAI API (I/O-bound) ✅ asyncio handles this
3. **Future: On-device inference** (e.g., menu recommendation) — CPU-bound ⚠️ GIL bottleneck

### Strategy for CPU-Bound AI Tasks

```python
import asyncio
from concurrent.futures import ProcessPoolExecutor

# Global process pool for CPU-intensive work
_ai_executor = ProcessPoolExecutor(max_workers=4)

async def run_ai_inference(model_input: dict) -> dict:
    """Offload CPU-intensive AI inference to a separate process."""
    loop = asyncio.get_running_loop()
    result = await loop.run_in_executor(
        _ai_executor,
        _sync_inference,  # Pure function — no shared state
        model_input,
    )
    return result

def _sync_inference(model_input: dict) -> dict:
    """Runs in a child process — no GIL contention with the event loop."""
    import onnxruntime as ort
    session = ort.InferenceSession("model.onnx")
    return session.run(None, model_input)
```

### When to Use Each Pattern

| Task Type | Pattern | Example |
|-----------|---------|---------|
| OpenAI API calls | `await httpx.post(...)` | Translation, working hours |
| Image preprocessing | `loop.run_in_executor(thread_pool, ...)` | Thumbnail generation |
| ML inference | `loop.run_in_executor(process_pool, ...)` | Menu recommendations |
| Batch processing | Celery / ARQ worker | Nightly analytics |

### Practical GIL Mitigation for OrderBuddy

For the current codebase, **the GIL is not a practical bottleneck** because:
1. All AI work is I/O-bound (HTTP calls to OpenAI)
2. Database queries are I/O-bound (Motor is fully async)
3. Payment gateway calls are I/O-bound

The GIL only becomes relevant if we add on-device inference. At that point, `ProcessPoolExecutor` with 4 workers on a 4-core machine gives equivalent throughput to Node.js worker threads.

---

## 3. PWA Real-Time Sync: WebSocket Scalability

### Current NestJS Setup

OrderBuddy uses Socket.IO via `@nestjs/websockets`:

```typescript
@WebSocketGateway({
  cors: { origin: [process.env.STORE_ENDPOINT, process.env.MENU_ENDPOINT] },
})
export class EventsGateway implements OnGatewayConnection {
  @WebSocketServer() server!: Socket;
  // Room-based pub/sub: restaurant_location rooms
}
```

Key characteristics:
- Socket.IO protocol (not raw WebSocket) — adds overhead but provides auto-reconnect, rooms, namespaces
- Single-process fan-out to all connected clients in a room
- Horizontal scaling requires Redis adapter (`@socket.io/redis-adapter`)

### FastAPI/Starlette WebSocket Comparison

```python
from fastapi import WebSocket, WebSocketDisconnect

class ConnectionManager:
    def __init__(self):
        self._rooms: dict[str, set[WebSocket]] = {}

    async def connect(self, websocket: WebSocket, room: str):
        await websocket.accept()
        self._rooms.setdefault(room, set()).add(websocket)

    async def broadcast_to_room(self, room: str, message: dict):
        connections = self._rooms.get(room, set())
        disconnected = []
        for ws in connections:
            try:
                await ws.send_json(message)
            except WebSocketDisconnect:
                disconnected.append(ws)
        for ws in disconnected:
            connections.discard(ws)

manager = ConnectionManager()

@app.websocket("/ws/orders/{restaurant_id}/{location_id}")
async def order_tracking(websocket: WebSocket, restaurant_id: str, location_id: str):
    room = f"{restaurant_id}_{location_id}"
    await manager.connect(websocket, room)
    try:
        while True:
            data = await websocket.receive_json()
            # Handle client messages (join_order, etc.)
    except WebSocketDisconnect:
        manager.disconnect(websocket, room)
```

### Scalability Comparison

| Factor | NestJS + Socket.IO | FastAPI + Starlette WebSockets |
|--------|-------------------|-------------------------------|
| Protocol overhead | Socket.IO framing + polling fallback | Raw WebSocket (lighter) |
| Connections per process | ~10K (V8 memory per connection) | ~50K (Python coroutines are lighter than JS closures for idle connections) |
| Horizontal scaling | Redis adapter (built-in) | Redis pub/sub (manual or via `broadcaster` library) |
| Auto-reconnect | Built into Socket.IO client | Must implement client-side or use socket.io-client |
| Binary support | Yes (native) | Yes (native) |
| Rooms/namespaces | Built-in | Manual (as shown above) or via `python-socketio` |

### Recommendation for OrderBuddy

For order tracking specifically:
1. **Keep Socket.IO protocol** — the PWA client already uses `socket.io-client`
2. Use `python-socketio` with `async_mode="asgi"` for drop-in compatibility:

```python
import socketio

sio = socketio.AsyncServer(async_mode="asgi", cors_allowed_origins="*")
socket_app = socketio.ASGIApp(sio, app)

@sio.on("store_joined")
async def handle_store_joined(sid, data):
    room = f"{data['restaurantId']}_{data['locationId']}"
    await sio.enter_room(sid, room)

@sio.on("order_ready_for_pickup")
async def handle_order_ready(sid, data):
    await sio.emit("order_ready_for_pickup", data, room=data["orderId"])
```

3. For horizontal scaling, attach the Redis manager:
```python
mgr = socketio.AsyncRedisManager("redis://localhost:6379")
sio = socketio.AsyncServer(client_manager=mgr, async_mode="asgi")
```

This gives us **protocol parity** with the existing PWA while gaining Python's async ecosystem benefits.

---

## 4. AI Latency & Cancellation

### The Problem

When a PWA user initiates an action that triggers AI (e.g., translation, menu recommendation) and then cancels (navigates away, closes browser), the server-side task should not continue consuming resources.

### Node.js Behavior (Current)

In NestJS, there's no built-in task cancellation. The OpenAI call continues even if the client disconnects:

```typescript
// Current: no cancellation awareness
async translateMessage(message: string, languageCodes: string[]) {
  const completion = await this.openai.responses.create({...});
  return JSON.parse(completion.output_text);
}
```

### FastAPI Cancellation Strategy

FastAPI/Starlette automatically cancels the handler coroutine when the client disconnects. We enhance this with explicit timeout control:

```python
import asyncio
from fastapi import Request

@router.post("/ai/translate")
async def translate(request: Request, body: TranslateRequest):
    try:
        result = await asyncio.wait_for(
            ai_service.translate(body.message, body.languages),
            timeout=15.0,  # Hard cap: 15 seconds
        )
        return result
    except asyncio.TimeoutError:
        raise HTTPException(504, "AI translation timed out")
    except asyncio.CancelledError:
        # Client disconnected — graceful cleanup
        logger.info("Client disconnected, cancelling AI task")
        raise
```

### Advanced Pattern: Cooperative Cancellation with Checkpoints

For long-running AI pipelines (e.g., batch translation of 50+ items):

```python
async def translate_many(messages: list[str], languages: list[str]) -> list[dict]:
    results = []
    for i, message in enumerate(messages):
        # Checkpoint: check if we've been cancelled
        await asyncio.sleep(0)  # Yields control, allows CancelledError to propagate

        translation = await asyncio.wait_for(
            _translate_single(message, languages),
            timeout=10.0,
        )
        results.append(translation)
    return results
```

### Client-Initiated Cancellation via AbortController

The PWA already uses `AbortController` for HTTP requests. FastAPI respects this:

```javascript
// PWA client
const controller = new AbortController();
const response = fetch("/ai/translate", {
  method: "POST",
  body: JSON.stringify(payload),
  signal: controller.signal,
});

// User navigates away
controller.abort(); // Server receives RST → CancelledError raised
```

### Task Group Pattern for Parallel AI Calls

```python
async def enrich_order_with_ai(order_data: dict) -> dict:
    """Run multiple AI tasks with a shared timeout and cancellation."""
    async with asyncio.TaskGroup() as tg:
        translation_task = tg.create_task(
            asyncio.wait_for(translate_items(order_data["items"]), timeout=10.0)
        )
        recommendation_task = tg.create_task(
            asyncio.wait_for(get_recommendations(order_data), timeout=5.0)
        )

    # If any task times out or is cancelled, all are cancelled
    return {
        "translations": translation_task.result(),
        "recommendations": recommendation_task.result(),
    }
```

### Comparison Summary

| Capability | NestJS (Current) | FastAPI (Migrated) |
|-----------|-----------------|-------------------|
| Client disconnect detection | Manual (`req.on('close')`) | Automatic (CancelledError) |
| Timeout control | `Promise.race` with setTimeout | `asyncio.wait_for()` — native |
| Task cancellation | Not built-in (requires RxJS) | `task.cancel()` — first-class |
| Resource cleanup on cancel | Manual | `try/finally` or `async with` |
| Parallel task management | `Promise.all` (no cancel propagation) | `asyncio.TaskGroup` (cancel propagates) |

---

## Summary of Migration Decisions

| Area | Decision | Rationale |
|------|----------|-----------|
| DI | FastAPI `Depends` + `lru_cache` | Sufficient for ~15 services; test-friendly via `dependency_overrides` |
| GIL mitigation | `ProcessPoolExecutor` for future CPU AI | Current AI is I/O-bound; no immediate GIL concern |
| WebSockets | `python-socketio` (ASGI) + Redis manager | Protocol compatibility with existing PWA; proven horizontal scaling |
| AI cancellation | `asyncio.wait_for` + cooperative checkpoints | Superior to NestJS: automatic disconnect detection + native timeouts |

---

## Appendix: Running the Migration

```bash
# Install dependencies
cd checkout_service
pip install -r requirements.txt

# Run the service
uvicorn app.main:app --reload --port 8000

# Run tests
pytest tests/ -v

# Run benchmarks (both services must be running)
python benchmark.py --nestjs-url http://localhost:3000 --fastapi-url http://localhost:8000 --requests 200
```
