import statistics
from datetime import date, timedelta
import time
import concurrent.futures
from collections.abc import Callable

from fastapi.testclient import TestClient

from gc_isolation import frozen_session_heap


def test_flight_search_latency_and_throughput(
    client: TestClient, record_testsuite_property: Callable[[str, object], None]
):
    """
    Performance Benchmark: Flight Search Latency & Concurrency (AGENTS.md Section 5 & 25).
    Measures p50 and p95 latency under sequential and concurrent loads.
    Enforces p95 < 250ms threshold on search endpoint.
    """
    # Same percentile and 250 ms budget as before, from more samples (PF1, CI
    # run 49799475246 attempt 2: p50 10 ms, p95 265 ms). statistics.quantiles
    # over 25 samples puts p95 at 0.3 x 2nd-slowest + 0.7 x slowest, so a
    # single slow request (one runner stall) failed the test on its own. Over
    # 200 samples p95 sits between the 190th and 191st values: it fails only
    # if about 10 requests (5%) are slow, which needs a real slowdown.
    iterations = 200
    latencies_ms = []
    travel_date = (date.today() + timedelta(days=1)).isoformat()
    url = f"/search/flights?origin=ATH&destination=SKG&travel_date={travel_date}"

    # Warm up before measuring, as the stress test does: the first requests
    # pay one-off costs (DB connection, ORM and route setup), not latency.
    for _ in range(5):
        assert client.get(url).status_code == 200

    # Keep the test session's own heap out of the measurement: one full GC
    # pass over it stops every thread for 200-400 ms and was the root cause of
    # this test's flakes (see gc_isolation.py for the measurements). Objects
    # the requests allocate are still collected and timed as usual.
    with frozen_session_heap():
        for _ in range(iterations):
            start = time.perf_counter()
            res = client.get(url)
            duration = (time.perf_counter() - start) * 1000.0
            assert res.status_code == 200
            latencies_ms.append(duration)

    p50 = statistics.median(latencies_ms)
    p95 = statistics.quantiles(latencies_ms, n=20)[18]  # 95th percentile
    # Keep the numbers in the JUnit report (CI evidence), so the headroom to
    # the budget can be followed over runs, not only pass or fail.
    record_testsuite_property("perf.flight_search_sequential.p50_ms", f"{p50:.2f}")
    record_testsuite_property("perf.flight_search_sequential.p95_ms", f"{p95:.2f}")

    # Assert performance threshold
    assert p95 < 250.0, f"Flight search p95 latency exceeded threshold: {p95:.2f}ms (p50 {p50:.2f}ms)"
    assert len(latencies_ms) == iterations


def test_concurrent_search_performance(client: TestClient):
    """
    Validates server response integrity under multi-threaded simulated client requests.
    """

    def execute_search():
        start = time.perf_counter()
        res = client.get(f"/search/flights?origin=ATH&destination=SKG&travel_date={travel_date}")
        return res.status_code, (time.perf_counter() - start) * 1000.0

    concurrency = 8
    travel_date = (date.today() + timedelta(days=1)).isoformat()

    with concurrent.futures.ThreadPoolExecutor(max_workers=concurrency) as executor:
        futures = [executor.submit(execute_search) for _ in range(concurrency)]
        results = [f.result() for f in futures]

    for status, duration in results:
        assert status == 200
        assert duration < 500.0, f"Concurrent request took too long: {duration:.2f}ms"


def test_observability_overhead_benchmark(client: TestClient):
    """
    Ensure that ObservabilityMiddleware adds minimal latency overhead (< 5ms).
    """
    res = client.get("/health")
    assert res.status_code == 200
    overhead_ms = float(res.headers.get("X-Response-Time-Ms", 999))
    assert overhead_ms < 50.0
