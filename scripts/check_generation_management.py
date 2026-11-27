
from datetime import timedelta

from app.db import pool, close_pool
from app.ids import new_id
from app.errors import APIError
from app.services.generations import (
    cancel_generation,
    list_generations,
)


def create_account(conn, name):
    return conn.execute(
        """
        INSERT INTO accounts (name, plan_id, period_start, credits_used)
        VALUES (%s, 'starter', date_trunc('month', now()), 10)
        RETURNING id, period_start
        """,
        (name,)
    ).fetchone()


def create_key(conn, account_id):
    key_id = new_id("key")

    conn.execute(
        """
        INSERT INTO api_keys (
            id, account_id, name, mode, scopes,
            prefix, key_hash
        )
        VALUES (%s, %s, 'management-test', 'live',
                ARRAY['generations:read', 'generations:write'],
                %s, %s)
        """,
        (key_id, account_id, new_id("prefix"), new_id("hash"))
    )

    return key_id


def create_job(
    conn,
    account_id,
    key_id,
    period_start,
    status="queued",
    credits=0
):
    job_id = new_id("job")

    conn.execute(
        """
        INSERT INTO jobs (
            id, account_id, key_id, mode, status,
            prompt, duration_sec, license,
            credits_charged, charged_period_start,
            worker_id, locked_until
        )
        VALUES (
            %s, %s, %s, 'live', %s,
            'Management test', 30, 'royalty_free',
            %s, %s,
            CASE WHEN %s = 'running' THEN 'test-worker' ELSE NULL END,
            CASE WHEN %s = 'running'
                 THEN now() + interval '5 minutes'
                 ELSE NULL END
        )
        """,
        (
            job_id, account_id, key_id, status,
            credits, period_start, status, status
        )
    )

    if credits:
        conn.execute(
            """
            INSERT INTO ledger (
                account_id, key_id, job_id, mode, kind,
                credits, credits_if_live, period_start, note
            )
            VALUES (%s, %s, %s, 'live', 'charge',
                    %s, %s, %s, 'Management test charge')
            """,
            (
                account_id, key_id, job_id,
                credits, credits, period_start
            )
        )

    return job_id


try:
    with pool().connection() as conn:
        with conn.transaction():
            account = create_account(conn, "management_test_account")
            other_account = create_account(conn, "management_other_account")

            account_id = account["id"]
            period_start = account["period_start"]

            key_id = create_key(conn, account_id)
            other_key_id = create_key(conn, other_account["id"])

            cancel_job_id = create_job(
                conn, account_id, key_id, period_start,
                credits=10
            )

            running_job_id = create_job(
                conn, account_id, key_id, period_start,
                status="running"
            )

            history_job_id = create_job(
                conn, account_id, key_id, period_start
            )

            create_job(
                conn,
                other_account["id"],
                other_key_id,
                other_account["period_start"]
            )

    context = {"account_id": account_id}

    # Queued cancellation and refund
    result = cancel_generation(context, cancel_job_id)
    assert result["status"] == "canceled"
    assert result["refunded"] is True
    assert result["credits_refunded"] == 10

    with pool().connection() as conn:
        account_balance = conn.execute(
            "SELECT credits_used FROM accounts WHERE id = %s",
            (account_id,)
        ).fetchone()["credits_used"]

        refund_count = conn.execute(
            """
            SELECT COUNT(*) AS total
            FROM ledger
            WHERE job_id = %s AND kind = 'refund'
            """,
            (cancel_job_id,)
        ).fetchone()["total"]

    assert account_balance == 0
    assert refund_count == 1
    print("Queued cancellation and credit refund: PASSED")

    # Duplicate cancellation must not refund again
    repeated = cancel_generation(context, cancel_job_id)
    assert repeated["status"] == "canceled"
    assert repeated["refunded"] is False

    with pool().connection() as conn:
        refund_count = conn.execute(
            """
            SELECT COUNT(*) AS total
            FROM ledger
            WHERE job_id = %s AND kind = 'refund'
            """,
            (cancel_job_id,)
        ).fetchone()["total"]

    assert refund_count == 1
    print("Duplicate cancellation protection: PASSED")

    # Running jobs must not be canceled
    try:
        cancel_generation(context, running_job_id)
        raise AssertionError("Running job was incorrectly canceled")
    except APIError as exc:
        assert exc.status == 409
        assert exc.code == "generation_not_cancelable"

    print("Running generation cancellation rejection: PASSED")

    # Account isolation and pagination
    first_page = list_generations(context, limit=1, offset=0)
    second_page = list_generations(context, limit=1, offset=1)

    assert first_page["pagination"]["total"] == 3
    assert len(first_page["data"]) == 1
    assert len(second_page["data"]) == 1
    assert first_page["data"][0]["id"] != second_page["data"][0]["id"]
    assert first_page["pagination"]["has_more"] is True

    print("Generation history pagination: PASSED")
    print("Account isolation: PASSED")

finally:
    close_pool()
