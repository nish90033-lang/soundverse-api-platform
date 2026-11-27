
from app.db import pool, close_pool
from app.services.keys import create_key
from app.security import hash_password
from app.ids import new_id


try:
    suffix = new_id("demo")

    with pool().connection() as conn:
        with conn.transaction():
            account = conn.execute(
                """
                INSERT INTO accounts (name, plan_id, period_start)
                VALUES (%s, 'starter', date_trunc('month', now()))
                RETURNING id
                """,
                (f"soundverse_demo_{suffix}",)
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
                    f"{suffix}@example.test",
                    hash_password("DemoPassword123!")
                )
            ).fetchone()

    key = create_key(
        account_id=account["id"],
        name="Swagger Demo Test Key",
        mode="test",
        scopes=[
            "generations:write",
            "generations:read"
        ],
        created_by=user["id"]
    )

    print("\nDemo account created successfully.")
    print("Account ID:", account["id"])
    print("API Key ID:", key["id"])
    print("Mode:", key["mode"])
    print("Scopes:", ", ".join(key["scopes"]))
    print("\nYOUR TEST API KEY:")
    print(key["secret"])
    print("\nCopy this key now. It will not be displayed again.")

finally:
    close_pool()
