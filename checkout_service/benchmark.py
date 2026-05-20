"""
Benchmarking script: Compare request latency between NestJS and FastAPI endpoints.

Usage:
    python benchmark.py --nestjs-url http://localhost:3000 --fastapi-url http://localhost:8000 --requests 100

Generates a summary table comparing p50, p95, p99, and mean latencies.
"""

import argparse
import asyncio
import json
import statistics
import time
from dataclasses import dataclass

import httpx


SAMPLE_PAYLOAD = {
    "originId": "69c6a2e6e1af8350b35b2609",
    "menuId": "683359e3d838d658d6cc1743",
    "items": [
        {
            "menuItemId": "frango-catupiry-orange-juice",
            "quantity": 1,
            "modifiers": [],
        },
    ],
    "paymentMethod": "wallet",
    "customerInfo": {
        "name": "Benchmark User",
        "phone": "+1555000111",
    },
}


@dataclass
class BenchmarkResult:
    service: str
    total_requests: int
    successful: int
    failed: int
    latencies_ms: list[float]

    @property
    def mean_ms(self) -> float:
        return statistics.mean(self.latencies_ms) if self.latencies_ms else 0

    @property
    def p50_ms(self) -> float:
        return statistics.median(self.latencies_ms) if self.latencies_ms else 0

    @property
    def p95_ms(self) -> float:
        if not self.latencies_ms:
            return 0
        sorted_l = sorted(self.latencies_ms)
        idx = int(len(sorted_l) * 0.95)
        return sorted_l[idx]

    @property
    def p99_ms(self) -> float:
        if not self.latencies_ms:
            return 0
        sorted_l = sorted(self.latencies_ms)
        idx = int(len(sorted_l) * 0.99)
        return sorted_l[idx]


async def run_benchmark(
    base_url: str, endpoint: str, num_requests: int, concurrency: int = 10
) -> BenchmarkResult:
    url = f"{base_url}{endpoint}"
    latencies: list[float] = []
    failed = 0
    semaphore = asyncio.Semaphore(concurrency)

    async def single_request(client: httpx.AsyncClient):
        nonlocal failed
        async with semaphore:
            start = time.perf_counter()
            try:
                resp = await client.post(url, json=SAMPLE_PAYLOAD)
                elapsed = (time.perf_counter() - start) * 1000
                if resp.status_code < 400:
                    latencies.append(elapsed)
                else:
                    failed += 1
                    latencies.append(elapsed)
            except Exception:
                failed += 1

    async with httpx.AsyncClient(timeout=30.0) as client:
        tasks = [single_request(client) for _ in range(num_requests)]
        await asyncio.gather(*tasks)

    service_name = "NestJS" if "3000" in base_url or "nest" in base_url.lower() else "FastAPI"
    return BenchmarkResult(
        service=service_name,
        total_requests=num_requests,
        successful=num_requests - failed,
        failed=failed,
        latencies_ms=latencies,
    )


def print_results(results: list[BenchmarkResult]):
    print("\n" + "=" * 70)
    print(f"{'BENCHMARK RESULTS':^70}")
    print("=" * 70)
    print(f"{'Service':<10} {'Requests':<10} {'OK':<6} {'Fail':<6} {'Mean':<10} {'P50':<10} {'P95':<10} {'P99':<10}")
    print("-" * 70)
    for r in results:
        print(
            f"{r.service:<10} {r.total_requests:<10} {r.successful:<6} {r.failed:<6} "
            f"{r.mean_ms:<10.2f} {r.p50_ms:<10.2f} {r.p95_ms:<10.2f} {r.p99_ms:<10.2f}"
        )
    print("=" * 70)
    print("(All latencies in milliseconds)\n")


async def main():
    parser = argparse.ArgumentParser(description="Benchmark NestJS vs FastAPI checkout endpoints")
    parser.add_argument("--nestjs-url", default="http://localhost:3000", help="NestJS base URL")
    parser.add_argument("--fastapi-url", default="http://localhost:8000", help="FastAPI base URL")
    parser.add_argument("--requests", type=int, default=100, help="Number of requests per service")
    parser.add_argument("--concurrency", type=int, default=10, help="Concurrent requests")
    args = parser.parse_args()

    print(f"Running benchmark: {args.requests} requests, concurrency={args.concurrency}")
    print(f"NestJS:  {args.nestjs_url}/order-app/checkout")
    print(f"FastAPI: {args.fastapi_url}/order-app/checkout")

    results = []

    print("\n→ Benchmarking NestJS...")
    nestjs_result = await run_benchmark(
        args.nestjs_url, "/order-app/checkout", args.requests, args.concurrency
    )
    nestjs_result.service = "NestJS"
    results.append(nestjs_result)

    print("→ Benchmarking FastAPI...")
    fastapi_result = await run_benchmark(
        args.fastapi_url, "/order-app/checkout", args.requests, args.concurrency
    )
    fastapi_result.service = "FastAPI"
    results.append(fastapi_result)

    print_results(results)


if __name__ == "__main__":
    asyncio.run(main())
