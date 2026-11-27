
from app.db import pool
from app.errors import APIError


def enforce_rate_limit(context, poll=False):
    account_id = context["account_id"]
    plan = context["plan"]

    hourly_limit = plan.get("requests_per_hour", plan.get("per_hour"))
    daily_limit = plan.get("requests_per_day", plan.get("per_day"))

    if hourly_limit is None or daily_limit is None:
        raise ValueError(
            "Plan must define requests_per_hour and requests_per_day."
        )

    if poll:
        hourly_limit = min(hourly_limit, 120)
        daily_limit = min(daily_limit, 5000)

    with pool().connection() as conn:
        rows = conn.execute(
            """
            INSERT INTO rate_counters (
                account_id,
                kind,
                window_start,
                count
            )
            VALUES
                (%s, 'hour', date_trunc('hour', now()), 1),
                (%s, 'day', date_trunc('day', now()), 1)
            ON CONFLICT (account_id, kind, window_start)
            DO UPDATE SET count = rate_counters.count + 1
            RETURNING kind, count
            """,
            (account_id, account_id)
        ).fetchall()

    counts = {row["kind"]: row["count"] for row in rows}

    if counts["hour"] > hourly_limit or counts["day"] > daily_limit:
        raise APIError(
            status=429,
            type_="rate_limit_error",
            code="rate_limit_exceeded",
            message="Request limit exceeded.",
            headers={"Retry-After": "60"},
            details={
                "hourly_limit": hourly_limit,
                "daily_limit": daily_limit,
                "hourly_count": counts["hour"],
                "daily_count": counts["day"]
            }
        )
