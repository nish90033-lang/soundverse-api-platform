
from app.db import pool, close_pool
from app.services.rate_limit import enforce_rate_limit
from app.errors import APIError


with pool().connection() as conn:
    account = conn.execute(
        """
        INSERT INTO accounts (name, plan_id, period_start)
        VALUES ('rate_limit_test_account', 'sandbox', date_trunc('month', now()))
        RETURNING id
        """
    ).fetchone()

context = {
    "account_id": account["id"],
    "plan": {
        "requests_per_hour": 2,
        "requests_per_day": 5
    }
}

try:
    enforce_rate_limit(context)
    print("Request 1: PASSED")

    enforce_rate_limit(context)
    print("Request 2: PASSED")

    try:
        enforce_rate_limit(context)
        raise AssertionError("Rate limit was not enforced")
    except APIError as exc:
        assert exc.status == 429
        assert exc.code == "rate_limit_exceeded"
        print("Rate limit enforcement: PASSED")
finally:
    close_pool()
