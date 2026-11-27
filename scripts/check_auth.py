
from app.db import pool, close_pool
from app.services.keys import create_key, revoke_key
from app.services.auth import authenticate
from app.errors import APIError


with pool().connection() as conn:
    account = conn.execute(
        """
        INSERT INTO accounts (name, plan_id, period_start)
        VALUES ('auth_test_account', 'starter', date_trunc('month', now()))
        RETURNING id
        """
    ).fetchone()

account_id = account["id"]

key = create_key(
    account_id=account_id,
    name="Authentication test",
    mode="test",
    scopes=["generations:read", "generations:write"]
)

context = authenticate(f"Bearer {key['secret']}")

assert context["account_id"] == account_id
assert context["mode"] == "test"
assert "generations:write" in context["scopes"]

print("API key creation: PASSED")
print("API key authentication: PASSED")

revoke_key(account_id, key["id"])

try:
    authenticate(f"Bearer {key['secret']}")
    raise AssertionError("Revoked key was accepted")
except APIError as exc:
    assert exc.code == "api_key_revoked"

print("API key revocation: PASSED")
close_pool()