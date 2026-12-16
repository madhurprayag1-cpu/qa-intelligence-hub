import asyncio
import pytest
from collections.abc import Callable
from datetime import date, timedelta
from fastapi.testclient import TestClient
from gc_isolation import frozen_session_heap
from load_generator import execute_load_test


@pytest.mark.anyio
async def test_load_generator_statistical_metrics():
    """
    Validates statistical percentile calculation, throughput, and error aggregation.
    """
    counter = 0

    async def mock_endpoint():
        nonlocal counter
        counter += 1
        await asyncio.sleep(0.001)

        class MockResp:
            status_code = 200

        return MockResp()

    res = await execute_load_test(
        request_fn=mock_endpoint,
        total_requests=40,
        concurrency=8,
    )

    assert res.total_requests == 40
    assert res.successful_requests == 40
    assert res.failed_requests == 0
    assert res.requests_per_second > 0
    assert res.min_latency_ms <= res.p50_latency_ms <= res.p95_latency_ms <= res.p99_latency_ms <= res.max_latency_ms
    assert res.status_codes.get(200) == 40


@pytest.mark.anyio
async def test_flight_search_stress_simulation(
    client: TestClient, record_testsuite_property: Callable[[str, object], None]
):
    """
    Validates server throughput and p95 latency under 200 ms (after warm-up) under concurrent flight search queries.
    p95 is taken over 200 requests at concurrency 6, with the test session's own heap frozen (PF1).
    """

    async def run_search():
        loop = asyncio.get_running_loop()
        travel_date = (date.today() + timedelta(days=1)).isoformat()
        resp = await loop.run_in_executor(
            None,
            lambda: client.get(f"/search/flights?origin=ATH&destination=SKG&travel_date={travel_date}"),
        )
        return resp

    # Same percentile and 200 ms budget as before, from more samples. With 30
    # samples p95 was the 2nd-slowest request, so one runner stall that hit
    # the `concurrency` in-flight requests together decided the result. With
    # 200 samples, p95 still fails if more than 10 requests (5%) miss 200 ms,
    # which needs a real slowdown rather than one pause.
    concurrency = 6
    total_requests = 200

    # Warm up before measuring. The first requests pay one-off costs (DB pool
    # connections, ORM mapper setup, route compilation) that are not request
    # latency; on a shared CI runner they pushed p95 past the budget on an
    # otherwise identical run (CI run 49378156595: 226.99 ms, then a pass).
    for _ in range(5):
        warm = await run_search()
        assert warm.status_code == 200
    # One concurrent burst too: sequential calls use one pooled DB connection,
    # so this opens the pooled connections the measured run needs. On
    # PostgreSQL the pool keeps 5 (app.db.database.PG_POOL_SIZE); a 6th
    # concurrent request uses an overflow connection, which is closed when it
    # is returned, so the measured run still opens a few new connections
    # (W22 PF1: 3-8 per run, about 6 ms each locally with SCRAM auth). That is
    # what the app really does at this concurrency, so it stays measured.
    burst = await asyncio.gather(*(run_search() for _ in range(concurrency)))
    assert all(r.status_code == 200 for r in burst)

    # Keep the test session's own heap out of the measurement: one full GC
    # pass over it stops every thread for 200-400 ms, and the requests here
    # are serialised, so one pause lands on every in-flight request at once
    # (up to `concurrency` samples). That was the root cause of this test's
    # flakes (CI run 49799475246: p95 429 ms, p50 60 ms); measurements in
    # gc_isolation.py. Objects the requests allocate are still collected and
    # timed as usual.
    with frozen_session_heap():
        res = await execute_load_test(
            request_fn=run_search,
            total_requests=total_requests,
            concurrency=concurrency,
        )
    # Keep the numbers in the JUnit report (CI evidence), so the headroom to
    # the budget can be followed over runs, not only pass or fail.
    record_testsuite_property("perf.flight_search_concurrent.p50_ms", f"{res.p50_latency_ms:.2f}")
    record_testsuite_property("perf.flight_search_concurrent.p95_ms", f"{res.p95_latency_ms:.2f}")

    assert res.total_requests == total_requests
    assert res.successful_requests == total_requests
    assert res.p95_latency_ms < 200.0, f"Concurrent flight search p95 too high: {res.p95_latency_ms}ms"
    assert res.status_codes.get(200) == total_requests


@pytest.mark.anyio
async def test_load_generator_error_resilience():
    """
    Validates that client-side and server-side errors are cleanly aggregated into error_summary.
    """

    async def failing_endpoint():
        class MockResp:
            status_code = 503

        return MockResp()

    res = await execute_load_test(
        request_fn=failing_endpoint,
        total_requests=20,
        concurrency=4,
    )

    assert res.total_requests == 20
    assert res.successful_requests == 0
    assert res.failed_requests == 20
    assert res.status_codes.get(503) == 20
