
from math import ceil
import hashlib
import json

from psycopg.types.json import Jsonb

from app.db import pool
from app.errors import APIError
from app.ids import new_id
from app.services.idempotency import begin, finish


LICENSE_COSTS = {
    "royalty_free": 1,
    "sync": 6,
    "full_ownership": 14,
}


def calculate_credits(duration_sec, license):
    if license not in LICENSE_COSTS:
        raise APIError(
            422,
            "invalid_request_error",
            "invalid_license",
            "Unsupported license."
        )

    return ceil(duration_sec / 60) * LICENSE_COSTS[license]


def create_generation(
    context,
    prompt,
    duration_sec,
    license,
    instrumental=False,
    metadata=None,
    idempotency_key=None
):
    if not isinstance(duration_sec, int) or isinstance(duration_sec, bool) or duration_sec < 1:
        raise APIError(
            422,
            "invalid_request_error",
            "invalid_duration",
            "Duration must be a positive integer."
        )

    if not isinstance(prompt, str) or not prompt.strip():
        raise APIError(
            422,
            "invalid_request_error",
            "invalid_prompt",
            "Prompt cannot be empty."
        )

    if not isinstance(metadata or {}, dict):
        raise APIError(
            422,
            "invalid_request_error",
            "invalid_metadata",
            "Metadata must be a JSON object."
        )

    if idempotency_key is not None:
        if (
            not isinstance(idempotency_key, str)
            or not idempotency_key.strip()
            or len(idempotency_key) > 255
        ):
            raise APIError(
                422,
                "invalid_request_error",
                "invalid_idempotency_key",
                "Idempotency key must be a non-empty string of at most 255 characters."
            )

        idempotency_key = idempotency_key.strip()

    account_id = context["account_id"]
    key_id = context["key_id"]
    mode = context["mode"]

    request_hash = hashlib.sha256(
        json.dumps(
            {
                "mode": mode,
                "prompt": prompt.strip(),
                "duration_sec": duration_sec,
                "license": license,
                "instrumental": instrumental,
                "metadata": metadata or {}
            },
            sort_keys=True,
            separators=(",", ":")
        ).encode()
    ).hexdigest()

    credits = calculate_credits(duration_sec, license)
    job_id = new_id("job")

    with pool().connection() as conn:
        with conn.transaction():

            if idempotency_key is not None:
                replay = begin(
                    conn,
                    account_id,
                    idempotency_key,
                    request_hash,
                    "POST /v1/generations"
                )

                if replay is not None:
                    return replay[1]

            account = conn.execute(
                """
                SELECT
                    a.*,
                    p.monthly_credits,
                    p.parallel_limit,
                    p.licenses,
                    p.allow_overage,
                    p.overage_cap_credits,
                    p.live_enabled,
                    p.max_duration_sec
                FROM accounts a
                JOIN plans p ON p.id = a.plan_id
                WHERE a.id = %s
                FOR UPDATE OF a
                """,
                (account_id,)
            ).fetchone()

            if not account:
                raise APIError(
                    404,
                    "resource_error",
                    "account_not_found",
                    "Account not found."
                )

            if mode == "live" and not account["live_enabled"]:
                raise APIError(
                    403,
                    "permission_error",
                    "live_mode_disabled",
                    "Live generation is not enabled for this plan."
                )

            if duration_sec > account["max_duration_sec"]:
                raise APIError(
                    422,
                    "invalid_request_error",
                    "invalid_duration",
                    "Requested duration exceeds the plan limit."
                )

            if license not in account["licenses"]:
                raise APIError(
                    403,
                    "permission_error",
                    "license_not_allowed",
                    "This license is not available on your plan."
                )

            active_jobs = conn.execute(
                """
                SELECT COUNT(*) AS total
                FROM jobs
                WHERE account_id = %s
                AND status IN ('queued', 'running')
                """,
                (account_id,)
            ).fetchone()["total"]

            if active_jobs >= account["parallel_limit"]:
                raise APIError(
                    429,
                    "rate_limit_error",
                    "parallel_limit_reached",
                    "Your plan's concurrent generation limit has been reached."
                )

            if mode == "live":
                projected_usage = account["credits_used"] + credits

                if projected_usage > account["monthly_credits"]:
                    if not account["allow_overage"]:
                        raise APIError(
                            402,
                            "billing_error",
                            "insufficient_credits",
                            "You have insufficient generation credits."
                        )

                    overage = projected_usage - account["monthly_credits"]

                    if (
                        account["overage_cap_credits"] is None
                        or overage > account["overage_cap_credits"]
                    ):
                        raise APIError(
                            402,
                            "billing_error",
                            "overage_limit_exceeded",
                            "Your plan's overage limit has been reached."
                        )

                conn.execute(
                    """
                    UPDATE accounts
                    SET credits_used = credits_used + %s
                    WHERE id = %s
                    """,
                    (credits, account_id)
                )

            conn.execute(
                """
                INSERT INTO jobs (
                    id, account_id, key_id, mode, status,
                    prompt, duration_sec, license, instrumental,
                    metadata, credits_charged, charged_period_start
                )
                VALUES (
                    %s, %s, %s, %s, 'queued',
                    %s, %s, %s, %s, %s, %s, %s
                )
                """,
                (
                    job_id,
                    account_id,
                    key_id,
                    mode,
                    prompt.strip(),
                    duration_sec,
                    license,
                    instrumental,
                    Jsonb(metadata or {}),
                    credits if mode == "live" else 0,
                    account["period_start"]
                )
            )

            conn.execute(
                """
                INSERT INTO ledger (
                    account_id, key_id, job_id, mode, kind,
                    credits, credits_if_live, period_start, note
                )
                VALUES (%s, %s, %s, %s, 'charge', %s, %s, %s, %s)
                """,
                (
                    account_id,
                    key_id,
                    job_id,
                    mode,
                    credits if mode == "live" else 0,
                    credits,
                    account["period_start"],
                    "Generation credit reservation"
                )
            )

            response = {
                "id": job_id,
                "status": "queued",
                "credits_charged": credits if mode == "live" else 0
            }

            if idempotency_key is not None:
                finish(
                    conn,
                    account_id,
                    idempotency_key,
                    202,
                    response
                )

    return response


def refund_generation(job_id, error_code, error_message, worker_id=None):
    with pool().connection() as conn:
        with conn.transaction():
            job = conn.execute(
                """
                SELECT *
                FROM jobs
                WHERE id = %s
                FOR UPDATE
                """,
                (job_id,)
            ).fetchone()

            if not job:
                raise APIError(
                    404,
                    "not_found_error",
                    "job_not_found",
                    "Generation job not found."
                )

            if job["status"] in ("failed", "succeeded", "canceled"):
                return {
                    "job_id": job_id,
                    "status": job["status"],
                    "refunded": False
                }

            if worker_id is not None:
                ownership = conn.execute(
                    """
                    SELECT id
                    FROM jobs
                    WHERE id = %s
                      AND status = 'running'
                      AND worker_id = %s
                      AND locked_until > now()
                    """,
                    (job_id, worker_id)
                ).fetchone()

                if not ownership:
                    return {
                        "job_id": job_id,
                        "status": job["status"],
                        "refunded": False,
                        "reason": "worker_ownership_lost"
                    }

            charge = conn.execute(
                """
                SELECT credits, credits_if_live
                FROM ledger
                WHERE job_id = %s AND kind = 'charge'
                """,
                (job_id,)
            ).fetchone()

            actual_refund = charge["credits"] if charge else 0
            equivalent_refund = charge["credits_if_live"] if charge else 0

            conn.execute(
                """
                UPDATE jobs
                SET status = 'failed',
                    error_code = %s,
                    error_message = %s,
                    completed_at = now(),
                    locked_until = NULL,
                    worker_id = NULL,
                    credits_charged = 0
                WHERE id = %s
                """,
                (error_code, error_message, job_id)
            )

            if (
                job["mode"] == "live"
                and actual_refund > 0
                and job["charged_period_start"] is not None
            ):
                updated = conn.execute(
                    """
                    UPDATE accounts
                    SET credits_used = credits_used - %s
                    WHERE id = %s
                      AND period_start = %s
                      AND credits_used >= %s
                    """,
                    (
                        actual_refund,
                        job["account_id"],
                        job["charged_period_start"],
                        actual_refund
                    )
                )

                if updated.rowcount != 1:
                    raise RuntimeError(
                        "Unable to reconcile generation refund with account credits."
                    )

            if charge and (actual_refund > 0 or equivalent_refund > 0):
                conn.execute(
                    """
                    INSERT INTO ledger (
                        account_id, key_id, job_id, mode,
                        kind, credits, credits_if_live,
                        period_start, note
                    )
                    VALUES (%s, %s, %s, %s, 'refund', %s, %s, %s, %s)
                    """,
                    (
                        job["account_id"],
                        job["key_id"],
                        job_id,
                        job["mode"],
                        -actual_refund,
                        -equivalent_refund,
                        job["charged_period_start"],
                        "Generation failed; credits refunded."
                    )
                )

            return {
                "job_id": job_id,
                "status": "failed",
                "refunded": actual_refund > 0,
                "credits_refunded": actual_refund,
                "credits_if_live_refunded": equivalent_refund
            }

def cancel_generation(context, job_id):
    account_id = context["account_id"]

    with pool().connection() as conn:
        with conn.transaction():
            job = conn.execute(
                """
                SELECT *
                FROM jobs
                WHERE id = %s
                  AND account_id = %s
                FOR UPDATE
                """,
                (job_id, account_id)
            ).fetchone()

            if not job:
                raise APIError(
                    404,
                    "resource_error",
                    "generation_not_found",
                    "Generation not found."
                )

            if job["status"] == "canceled":
                return {
                    "id": job_id,
                    "status": "canceled",
                    "refunded": False
                }

            if job["status"] != "queued":
                raise APIError(
                    409,
                    "resource_error",
                    "generation_not_cancelable",
                    "Only queued generations can be canceled."
                )

            charge = conn.execute(
                """
                SELECT credits, credits_if_live
                FROM ledger
                WHERE job_id = %s
                  AND kind = 'charge'
                """,
                (job_id,)
            ).fetchone()

            actual_refund = charge["credits"] if charge else 0
            equivalent_refund = (
                charge["credits_if_live"] if charge else 0
            )

            if job["mode"] == "live" and actual_refund > 0:
                updated = conn.execute(
                    """
                    UPDATE accounts
                    SET credits_used = credits_used - %s
                    WHERE id = %s
                      AND period_start = %s
                      AND credits_used >= %s
                    """,
                    (
                        actual_refund,
                        account_id,
                        job["charged_period_start"],
                        actual_refund
                    )
                )

                if updated.rowcount != 1:
                    raise RuntimeError(
                        "Unable to reconcile cancellation refund."
                    )

            conn.execute(
                """
                UPDATE jobs
                SET status = 'canceled',
                    credits_charged = 0,
                    completed_at = now()
                WHERE id = %s
                  AND status = 'queued'
                """,
                (job_id,)
            )

            if charge and (
                actual_refund > 0 or equivalent_refund > 0
            ):
                conn.execute(
                    """
                    INSERT INTO ledger (
                        account_id,
                        key_id,
                        job_id,
                        mode,
                        kind,
                        credits,
                        credits_if_live,
                        period_start,
                        note
                    )
                    VALUES (
                        %s, %s, %s, %s,
                        'refund', %s, %s, %s, %s
                    )
                    """,
                    (
                        account_id,
                        job["key_id"],
                        job_id,
                        job["mode"],
                        -actual_refund,
                        -equivalent_refund,
                        job["charged_period_start"],
                        "Queued generation canceled."
                    )
                )

            return {
                "id": job_id,
                "status": "canceled",
                "refunded": actual_refund > 0,
                "credits_refunded": actual_refund
            }

def list_generations(context, limit=20, offset=0):
    if not 1 <= limit <= 100:
        raise APIError(
            422,
            "invalid_request_error",
            "invalid_limit",
            "Limit must be between 1 and 100."
        )

    if offset < 0:
        raise APIError(
            422,
            "invalid_request_error",
            "invalid_offset",
            "Offset cannot be negative."
        )

    with pool().connection() as conn:
        rows = conn.execute(
            """
            SELECT
                id,
                status,
                duration_sec,
                license,
                instrumental,
                credits_charged,
                model,
                output_duration_sec,
                output_format,
                error_code,
                created_at,
                started_at,
                completed_at
            FROM jobs
            WHERE account_id = %s
            ORDER BY created_at DESC, id DESC
            LIMIT %s OFFSET %s
            """,
            (context["account_id"], limit, offset)
        ).fetchall()

        total = conn.execute(
            """
            SELECT COUNT(*) AS total
            FROM jobs
            WHERE account_id = %s
            """,
            (context["account_id"],)
        ).fetchone()["total"]

    return {
        "data": [dict(row) for row in rows],
        "pagination": {
            "limit": limit,
            "offset": offset,
            "total": total,
            "has_more": offset + len(rows) < total
        }
    }
