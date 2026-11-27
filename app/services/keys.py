
from datetime import datetime, timedelta, timezone
from psycopg.types.json import Jsonb
from ..db import pool
from ..errors import APIError
from ..ids import new_id
from ..security import generate_api_key


def create_key(account_id, name, mode, scopes, created_by=None):
    if mode not in ("test", "live"):
        raise APIError(422, "invalid_request_error", "invalid_key_mode", "Invalid key mode.")

    if not scopes:
        raise APIError(422, "invalid_request_error", "invalid_scopes", "At least one scope is required.")

    with pool().connection() as conn:
        account = conn.execute(
            """
            SELECT a.*, p.live_enabled
            FROM accounts a
            JOIN plans p ON p.id = a.plan_id
            WHERE a.id = %s
            FOR UPDATE OF a
            """,
            (account_id,)
        ).fetchone()

        if not account:
            raise APIError(404, "invalid_request_error", "account_not_found", "Account not found.")

        if mode == "live" and not account["live_enabled"]:
            raise APIError(403, "permission_error", "live_mode_not_enabled", "Live mode is not enabled.")

        if mode == "live":
            user = conn.execute(
                "SELECT role, email_verified_at FROM users WHERE id = %s AND account_id = %s",
                (created_by, account_id)
            ).fetchone()

            if not user or user["role"] != "owner" or not user["email_verified_at"]:
                raise APIError(403, "permission_error", "owner_verification_required", "A verified account owner is required for live keys.")

        secret, prefix, key_hash = generate_api_key(mode)
        key_id = new_id("key")

        conn.execute(
            """
            INSERT INTO api_keys
            (id, account_id, name, mode, scopes, prefix, key_hash, created_by)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (key_id, account_id, name, mode, scopes, prefix, key_hash, created_by)
        )

        conn.execute(
            """
            INSERT INTO audit_log
            (account_id, user_id, action, resource_type, resource_id)
            VALUES (%s, %s, 'api_key.created', 'api_key', %s)
            """,
            (account_id, created_by, key_id)
        )

    return {
        "id": key_id,
        "name": name,
        "mode": mode,
        "scopes": scopes,
        "secret": secret,
        "prefix": prefix
    }


def revoke_key(account_id, key_id, user_id=None):
    with pool().connection() as conn:
        row = conn.execute(
            """
            UPDATE api_keys
            SET revoked_at = now()
            WHERE id = %s AND account_id = %s AND revoked_at IS NULL
            RETURNING id
            """,
            (key_id, account_id)
        ).fetchone()

        if not row:
            raise APIError(404, "invalid_request_error", "key_not_found", "API key not found.")

        conn.execute(
            """
            INSERT INTO audit_log
            (account_id, user_id, action, resource_type, resource_id)
            VALUES (%s, %s, 'api_key.revoked', 'api_key', %s)
            """,
            (account_id, user_id, key_id)
        )

    return {"id": key_id, "revoked": True}


def rotate_key(account_id, key_id, user_id=None, grace_seconds=86400):
    with pool().connection() as conn:
        old = conn.execute(
            """
            SELECT *
            FROM api_keys
            WHERE id = %s AND account_id = %s
            FOR UPDATE
            """,
            (key_id, account_id)
        ).fetchone()

        if not old or old["revoked_at"] or old["expires_at"]:
            raise APIError(404, "invalid_request_error", "key_not_found", "Active API key not found.")

        secret, prefix, key_hash = generate_api_key(old["mode"])
        new_key_id = new_id("key")

        conn.execute(
            """
            INSERT INTO api_keys
            (id, account_id, name, mode, scopes, prefix, key_hash, created_by, replaces)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (
                new_key_id, account_id, old["name"], old["mode"],
                old["scopes"], prefix, key_hash, user_id, key_id
            )
        )

        expires_at = datetime.now(timezone.utc) + timedelta(seconds=grace_seconds)

        conn.execute(
            """
            UPDATE api_keys
            SET expires_at = %s, rotated_to = %s
            WHERE id = %s
            """,
            (expires_at, new_key_id, key_id)
        )

        conn.execute(
            """
            INSERT INTO audit_log
            (account_id, user_id, action, resource_type, resource_id, metadata)
            VALUES (%s, %s, 'api_key.rotated', 'api_key', %s, %s)
            """,
            (account_id, user_id, key_id, Jsonb({"rotated_to": new_key_id}))
        )

    return {
        "id": new_key_id,
        "name": old["name"],
        "mode": old["mode"],
        "scopes": old["scopes"],
        "secret": secret,
        "prefix": prefix,
        "previous_key_expires_at": expires_at.isoformat()
    }

def list_keys(account_id):
    with pool().connection() as conn:
        rows = conn.execute(
            """
            SELECT
                id,
                name,
                mode,
                scopes,
                prefix,
                created_at,
                last_used_at,
                revoked_at,
                expires_at,
                rotated_to
            FROM api_keys
            WHERE account_id = %s
            ORDER BY created_at DESC
            """,
            (account_id,)
        ).fetchall()

    return {
        "data": [
            {
                "id": row["id"],
                "name": row["name"],
                "mode": row["mode"],
                "scopes": row["scopes"],
                "prefix": row["prefix"],
                "created_at": row["created_at"],
                "last_used_at": row["last_used_at"],
                "revoked_at": row["revoked_at"],
                "expires_at": row["expires_at"],
                "rotated_to": row["rotated_to"]
            }
            for row in rows
        ]
    }
