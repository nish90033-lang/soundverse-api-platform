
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
                'growth_overage_test',
                'growth',
                date_trunc('month', now()),
                2000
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
                f"growth_{new_id('usr')}@example.test",
                hash_password("TestPassword123!")
            )
        ).fetchone()

    key = create_key(
        account_id=account["id"],
        name="Growth overage test",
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

    result = create_generation(
        context,
        "Growth overage test generation",
        60,
        "royalty_free"
    )

    with pool().connection() as conn:
        account_after = conn.execute(
            "SELECT credits_used FROM accounts WHERE id = %s",
            (account["id"],)
        ).fetchone()

        ledger = conn.execute(
            """
            SELECT credits, credits_if_live
            FROM ledger
            WHERE job_id = %s
            """,
            (result["id"],)
        ).fetchone()

    assert account_after["credits_used"] == 2001
    assert ledger["credits"] == 1
    assert ledger["credits_if_live"] == 1

    print("Growth overage generation: PASSED")
    print("Overage usage recorded: PASSED")

    with pool().connection() as conn:
        conn.execute(
            """
            UPDATE accounts
            SET credits_used = 12000
            WHERE id = %s
            """,
            (account["id"],)
        )

    try:
        create_generation(
            context,
            "Overage cap test",
            60,
            "royalty_free"
        )
        raise AssertionError("Overage cap was not enforced")
    except APIError as exc:
        assert exc.code == "overage_limit_exceeded"

    print("Growth overage cap enforcement: PASSED")

finally:
    close_pool()
