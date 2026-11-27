
import hmac
from datetime import datetime, timezone

from ..db import pool
from ..errors import APIError
from ..security import parse_api_key, sha256


def authenticate(authorization):
    if not authorization or not authorization.lower().startswith("bearer "):
        raise APIError(
            401,
            "authentication_error",
            "missing_api_key",
            "Send 'Authorization: Bearer <key>'."
        )

    raw = authorization[7:].strip()
    parsed = parse_api_key(raw)

    invalid = APIError(
        401,
        "authentication_error",
        "invalid_api_key",
        "The API key is not valid."
    )

    if not parsed:
        raise invalid

    mode, prefix = parsed

    with pool().connection() as conn:
        row = conn.execute(
            """
            SELECT k.*, row_to_json(p) AS plan
            FROM api_keys k
            JOIN accounts a ON a.id = k.account_id
            JOIN plans p ON p.id = a.plan_id
            WHERE k.prefix = %s
            """,
            (prefix,)
        ).fetchone()

        if (
            not row
            or row["mode"] != mode
            or not hmac.compare_digest(row["key_hash"], sha256(raw))
        ):
            raise invalid

        if row["revoked_at"]:
            raise APIError(
                401,
                "authentication_error",
                "api_key_revoked",
                "This API key was revoked."
            )

        if row["expires_at"] and row["expires_at"] <= datetime.now(timezone.utc):
            raise APIError(
                401,
                "authentication_error",
                "api_key_expired",
                "Expired after rotation."
            )

        conn.execute(
            """
            UPDATE api_keys
            SET last_used_at = now()
            WHERE id = %s
            AND (
                last_used_at IS NULL
                OR last_used_at < now() - interval '60 seconds'
            )
            """,
            (row["id"],)
        )

    return {
        "account_id": row["account_id"],
        "key_id": row["id"],
        "mode": row["mode"],
        "scopes": row["scopes"],
        "plan": row["plan"]
    }
