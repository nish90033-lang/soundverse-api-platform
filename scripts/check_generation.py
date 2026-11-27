
from app.db import pool, close_pool
from app.services.keys import create_key
from app.services.generations import create_generation, calculate_credits
from app.errors import APIError
from app.security import hash_password
from app.ids import new_id


def create_account(name, plan_id):
    with pool().connection() as conn:
        account = conn.execute(
            """
            INSERT INTO accounts (name, plan_id, period_start)
            VALUES (%s, %s, date_trunc('month', now()))
            RETURNING id
            """,
            (name, plan_id)
        ).fetchone()

        user = conn.execute(
            """
            INSERT INTO users (
                account_id, email, password_hash, role, email_verified_at
            )
            VALUES (%s, %s, %s, 'owner', now())
            RETURNING id
            """,
            (
                account["id"],
                f"{name}_{new_id('usr')}@example.test",
                hash_password("TestPassword123!")
            )
        ).fetchone()

    return account["id"], user["id"]


def create_context(account_id, user_id, mode):
    key = create_key(
        account_id=account_id,
        name="Generation integration test",
        mode=mode,
        scopes=["generations:read", "generations:write"],
        created_by=user_id
    )

    return {
        "account_id": account_id,
        "key_id": key["id"],
        "mode": mode,
        "scopes": key["scopes"]
    }


try:
    starter_id, starter_user = create_account(
        "generation_starter_test", "starter"
    )

    live_context = create_context(starter_id, starter_user, "live")
    test_context = create_context(starter_id, starter_user, "test")

    result = create_generation(
        live_context, "Acoustic pop", 61, "royalty_free"
    )

    assert result["credits_charged"] == 2

    with pool().connection() as conn:
        account = conn.execute(
            "SELECT credits_used FROM accounts WHERE id = %s",
            (starter_id,)
        ).fetchone()

        ledger = conn.execute(
            """
            SELECT credits, credits_if_live
            FROM ledger WHERE job_id = %s
            """,
            (result["id"],)
        ).fetchone()

    assert account["credits_used"] == 2
    assert ledger["credits"] == 2
    assert ledger["credits_if_live"] == 2

    print("Live generation billing: PASSED")

    test_result = create_generation(
        test_context, "Test generation", 121, "sync"
    )

    assert test_result["credits_charged"] == 0

    with pool().connection() as conn:
        account = conn.execute(
            "SELECT credits_used FROM accounts WHERE id = %s",
            (starter_id,)
        ).fetchone()

        ledger = conn.execute(
            """
            SELECT credits, credits_if_live
            FROM ledger WHERE job_id = %s
            """,
            (test_result["id"],)
        ).fetchone()

    assert account["credits_used"] == 2
    assert ledger["credits"] == 0
    assert ledger["credits_if_live"] == 18

    print("Free test generation: PASSED")

    try:
        create_generation(
            live_context, "Unsupported license", 60, "full_ownership"
        )
        raise AssertionError("Unsupported license was accepted")
    except APIError as exc:
        assert exc.code == "license_not_allowed"

    print("Plan license enforcement: PASSED")

    assert calculate_credits(90, "sync") == 12

    print("Generation pricing: PASSED")

finally:
    close_pool()
