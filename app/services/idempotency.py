
from psycopg.types.json import Jsonb

from app.errors import APIError


def begin(conn, account_id, key, request_hash, route):
    inserted = conn.execute(
        """
        INSERT INTO idempotency_keys (
            account_id, key, request_hash, route
        )
        VALUES (%s, %s, %s, %s)
        ON CONFLICT DO NOTHING
        RETURNING 1
        """,
        (account_id, key, request_hash, route)
    ).fetchone()

    if inserted:
        return None

    row = conn.execute(
        """
        SELECT request_hash, route, response_status, response_body
        FROM idempotency_keys
        WHERE account_id = %s AND key = %s
        """,
        (account_id, key)
    ).fetchone()

    if not row:
        raise APIError(
            409,
            "conflict_error",
            "idempotency_conflict",
            "Unable to resolve the idempotency key."
        )

    if row["request_hash"] != request_hash or row["route"] != route:
        raise APIError(
            422,
            "invalid_request_error",
            "idempotency_key_reuse",
            "Idempotency key was used with a different request."
        )

    return row["response_status"], row["response_body"]


def finish(conn, account_id, key, status, body):
    conn.execute(
        """
        UPDATE idempotency_keys
        SET response_status = %s,
            response_body = %s
        WHERE account_id = %s AND key = %s
        """,
        (status, Jsonb(body), account_id, key)
    )
