
import uuid
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

from app.db import pool, close_pool
from app.errors import APIError
from app.security import hash_password
from app.services.keys import create_key
from app.services.generations import create_generation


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

    return account_id, user_id


def create_context(account_id, owner_id):
    key = create_key(
        account_id,
        "Idempotency Test Key",
        "live",
        ["generation:create"],
        created_by=owner_id
    )

    return {
        "account_id": account_id,
        "key_id": key["id"],
        "mode": "live",
        "plan": {}
    }


def get_counts(account_id, job_id):
    with pool().connection() as conn:
        jobs = conn.execute(
            """
            SELECT COUNT(*) AS total
            FROM jobs
            WHERE account_id = %s
            """,
            (account_id,)
        ).fetchone()["total"]

        charges = conn.execute(
            """
            SELECT COUNT(*) AS total
            FROM ledger
            WHERE account_id = %s
              AND job_id = %s
              AND kind = 'charge'
            """,
            (account_id, job_id)
        ).fetchone()["total"]

        account = conn.execute(
            """
            SELECT credits_used
            FROM accounts
            WHERE id = %s
            """,
            (account_id,)
        ).fetchone()

    return jobs, charges, account["credits_used"]


def check_replay():
    account_id, owner_id = create_test_account("Idempotency Replay Test")
    context = create_context(account_id, owner_id)

    first = create_generation(
        context,
        "Idempotency test song",
        60,
        "royalty_free",
        idempotency_key="replay-test-001"
    )

    second = create_generation(
        context,
        "Idempotency test song",
        60,
        "royalty_free",
        idempotency_key="replay-test-001"
    )

    assert first == second

    jobs, charges, credits = get_counts(account_id, first["id"])

    assert jobs == 1
    assert charges == 1
    assert credits == 1

    print("Idempotency replay: PASSED")


def check_key_reuse():
    account_id, owner_id = create_test_account("Idempotency Reuse Test")
    context = create_context(account_id, owner_id)

    create_generation(
        context,
        "Original prompt",
        60,
        "royalty_free",
        idempotency_key="reuse-test-001"
    )

    try:
        create_generation(
            context,
            "Different prompt",
            60,
            "royalty_free",
            idempotency_key="reuse-test-001"
        )
    except APIError as exc:
        assert exc.status == 422
        assert exc.code == "idempotency_key_reuse"
    else:
        raise AssertionError("Different request was accepted with the same key")

    print("Idempotency key reuse protection: PASSED")


def check_concurrent_requests():
    account_id, owner_id = create_test_account("Idempotency Concurrency Test")
    context = create_context(account_id, owner_id)

    workers = 10
    barrier = Barrier(workers)

    def send_request(_):
        barrier.wait()

        return create_generation(
            context,
            "Concurrent idempotency song",
            60,
            "royalty_free",
            idempotency_key="concurrent-test-001"
        )

    with ThreadPoolExecutor(max_workers=workers) as executor:
        results = list(executor.map(send_request, range(workers)))

    job_ids = {result["id"] for result in results}

    assert len(job_ids) == 1

    job_id = results[0]["id"]
    jobs, charges, credits = get_counts(account_id, job_id)

    assert jobs == 1
    assert charges == 1
    assert credits == 1

    print("Concurrent idempotency protection: PASSED")
    print(f"Concurrent requests: {workers}")
    print(f"Unique jobs created: {len(job_ids)}")
    print(f"Ledger charges: {charges}")


if __name__ == "__main__":
    try:
        check_replay()
        check_key_reuse()
        check_concurrent_requests()
        print("\nAll idempotency tests passed.")
    finally:
        close_pool()
