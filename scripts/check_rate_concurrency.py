
from concurrent.futures import ThreadPoolExecutor
from app.db import pool, close_pool
from app.services.rate_limit import enforce_rate_limit
from app.errors import APIError


with pool().connection() as conn:
    account = conn.execute(
        """
        INSERT INTO accounts (name, plan_id, period_start)
        VALUES ('rate_concurrency_test', 'sandbox', date_trunc('month', now()))
        RETURNING id
        """
    ).fetchone()

context = {
    "account_id": account["id"],
    "plan": {
        "requests_per_hour": 5,
        "requests_per_day": 100
    }
}


def make_request(_):
    try:
        enforce_rate_limit(context)
        return "allowed"
    except APIError as exc:
        if exc.status == 429:
            return "limited"
        raise


try:
    with ThreadPoolExecutor(max_workers=20) as executor:
        results = list(executor.map(make_request, range(20)))

    allowed = results.count("allowed")
    limited = results.count("limited")

    print(f"Allowed requests: {allowed}")
    print(f"Rate-limited requests: {limited}")

    assert allowed == 5
    assert limited == 15

    print("Concurrent rate limiting: PASSED")
finally:
    close_pool()
