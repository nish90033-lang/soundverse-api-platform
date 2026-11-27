
from concurrent.futures import ThreadPoolExecutor
from collections import Counter

from app.db import pool, close_pool
from app.ids import new_id
from app.security import hash_password
from app.services.keys import create_key
from app.services.generations import create_generation
from app.errors import APIError


try:
    with pool().connection() as conn:
        account = conn.execute(
            """
            INSERT INTO accounts (
                name, plan_id, period_start, credits_used
            )
            VALUES (
                'billing_concurrency_test',
                'starter',
                date_trunc('month', now()),
                195
            )
            RETURNING id
            """
        ).fetchone()

        user = conn.execute(
            """
            INSERT INTO users (
                account_id, email, password_hash,
                role, email_verified_at
            )
            VALUES (%s, %s, %s, 'owner', now())
            RETURNING id
            """,
            (
                account["id"],
                f"billing_{new_id('usr')}@example.test",
                hash_password("TestPassword123!")
            )
        ).fetchone()

    key = create_key(
        account_id=account["id"],
        name="Concurrent billing test",
        mode="live",
        scopes=["generations:write", "generations:read"],
        created_by=user["id"]
    )

    context = {
        "account_id": account["id"],
        "key_id": key["id"],
        "mode": "live",
        "scopes": key["scopes"]
    }

    def make_generation(index):
        try:
            return create_generation(
                context,
                f"Concurrent generation {index}",
                60,
                "royalty_free"
            )
        except APIError as exc:
            return exc.code

    with ThreadPoolExecutor(max_workers=10) as executor:
        results = list(executor.map(make_generation, range(10)))

    succeeded = sum(isinstance(result, dict) for result in results)
    rejected_results = [
        result for result in results
        if not isinstance(result, dict)
    ]
    rejection_counts = Counter(rejected_results)

    with pool().connection() as conn:
        account_after = conn.execute(
            "SELECT credits_used FROM accounts WHERE id = %s",
            (account["id"],)
        ).fetchone()

        ledger_count = conn.execute(
            """
            SELECT COUNT(*) AS total
            FROM ledger
            WHERE account_id = %s
              AND kind = 'charge'
            """,
            (account["id"],)
        ).fetchone()["total"]

    rejected = len(rejected_results)

    print(f"Successful generations: {succeeded}")
    print(f"Rejected generations: {rejected}")
    print(f"Rejection reasons: {dict(rejection_counts)}")
    print(f"Final credits used: {account_after['credits_used']}")
    print(f"Ledger charges: {ledger_count}")

    assert succeeded == 3, "Expected exactly 3 successful generations"
    assert rejected == 7, "Expected exactly 7 rejected generations"
    assert rejection_counts["parallel_limit_reached"] == 7
    assert account_after["credits_used"] == 198
    assert ledger_count == 3

    print("Concurrent billing and parallel enforcement: PASSED")

finally:
    close_pool()
