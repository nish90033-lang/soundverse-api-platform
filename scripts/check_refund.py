
import uuid

from app.db import pool, close_pool
from app.security import hash_password
from app.services.keys import create_key
from app.services.generations import create_generation, refund_generation


def create_test_account(name):
    account_id = str(uuid.uuid4())
    user_id = str(uuid.uuid4())

    with pool().connection() as conn:
        with conn.transaction():
            conn.execute(
                """
                INSERT INTO accounts (id, name, plan_id, period_start)
                VALUES (%s, %s, 'starter', date_trunc('month', now()))
                """,
                (account_id, name)
            )

            conn.execute(
                """
                INSERT INTO users (
                    id, account_id, email, password_hash,
                    role, email_verified_at
                )
                VALUES (%s, %s, %s, %s, 'owner', now())
                """,
                (
                    user_id,
                    account_id,
                    f"{user_id}@example.test",
                    hash_password("TestPassword123!")
                )
            )

    return account_id


def get_owner_id(account_id):
    with pool().connection() as conn:
        row = conn.execute(
            """
            SELECT id
            FROM users
            WHERE account_id = %s AND role = 'owner'
            ORDER BY created_at
            LIMIT 1
            """,
            (account_id,)
        ).fetchone()

    return row["id"]


def check_live_refund():
    account_id = create_test_account("Refund Live Test")
    owner_id = get_owner_id(account_id)

    key = create_key(
        account_id,
        "Refund Live Key",
        "live",
        ["generation:create"],
        created_by=owner_id
    )

    context = {
        "account_id": account_id,
        "key_id": key["id"],
        "mode": "live",
        "plan": {}
    }

    job = create_generation(
        context,
        "Refund test generation",
        60,
        "royalty_free"
    )

    result = refund_generation(
        job["id"],
        "provider_error",
        "Simulated provider failure"
    )

    with pool().connection() as conn:
        account = conn.execute(
            "SELECT credits_used FROM accounts WHERE id = %s",
            (account_id,)
        ).fetchone()

        refunds = conn.execute(
            """
            SELECT COUNT(*) AS total, SUM(credits) AS credits
            FROM ledger
            WHERE job_id = %s AND kind = 'refund'
            """,
            (job["id"],)
        ).fetchone()

    assert result["refunded"] is True
    assert account["credits_used"] == 0
    assert refunds["total"] == 1
    assert refunds["credits"] == -1

    duplicate = refund_generation(
        job["id"],
        "provider_error",
        "Duplicate refund attempt"
    )

    assert duplicate["refunded"] is False

    with pool().connection() as conn:
        refund_count = conn.execute(
            """
            SELECT COUNT(*) AS total
            FROM ledger
            WHERE job_id = %s AND kind = 'refund'
            """,
            (job["id"],)
        ).fetchone()

    assert refund_count["total"] == 1

    print("Live refund and duplicate protection: PASSED")


def check_test_mode_refund():
    account_id = create_test_account("Refund Test Mode")
    owner_id = get_owner_id(account_id)

    key = create_key(
        account_id,
        "Refund Test Key",
        "test",
        ["generation:create"],
        created_by=owner_id
    )

    context = {
        "account_id": account_id,
        "key_id": key["id"],
        "mode": "test",
        "plan": {}
    }

    job = create_generation(
        context,
        "Test mode refund generation",
        60,
        "sync"
    )

    result = refund_generation(
        job["id"],
        "provider_error",
        "Simulated test-mode failure"
    )

    with pool().connection() as conn:
        account = conn.execute(
            "SELECT credits_used FROM accounts WHERE id = %s",
            (account_id,)
        ).fetchone()

        refund = conn.execute(
            """
            SELECT credits, credits_if_live
            FROM ledger
            WHERE job_id = %s AND kind = 'refund'
            """,
            (job["id"],)
        ).fetchone()

    assert account["credits_used"] == 0
    assert refund is not None
    assert refund["credits"] == 0
    assert refund["credits_if_live"] == -6
    assert result["credits_refunded"] == 0
    assert result["credits_if_live_refunded"] == 6

    print("Test-mode refund accounting: PASSED")


if __name__ == "__main__":
    try:
        check_live_refund()
        check_test_mode_refund()
    finally:
        close_pool()
