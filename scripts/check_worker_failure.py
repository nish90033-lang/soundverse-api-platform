
import uuid

from app.db import pool, close_pool
from app.ids import new_id
from app.security import generate_api_key
from app.services.worker import process_job, claim_job
from app.services.generations import refund_generation


def main():
    account_id = str(uuid.uuid4())
    job_id = new_id("job")
    key_id = new_id("key")
    worker_id = "worker-failure-test"

    try:
        with pool().connection() as conn:
            with conn.transaction():
                plan = conn.execute(
                    "SELECT id FROM plans WHERE lower(name) = 'starter' LIMIT 1"
                ).fetchone()

                if not plan:
                    raise RuntimeError("Starter plan not found")

                account = conn.execute(
                    """
                    INSERT INTO accounts (id, name, plan_id, period_start)
                    VALUES (%s, %s, %s, date_trunc('month', now()))
                    RETURNING period_start
                    """,
                    (account_id, "Worker Failure Test", plan["id"])
                ).fetchone()

                secret, prefix, key_hash = generate_api_key("test")

                conn.execute(
                    """
                    INSERT INTO api_keys (
                        id, account_id, name, mode, prefix, key_hash, scopes
                    )
                    VALUES (%s, %s, %s, 'test', %s, %s, %s)
                    """,
                    (
                        key_id,
                        account_id,
                        "Worker Failure Test Key",
                        prefix,
                        key_hash,
                        ["generations:create"]
                    )
                )

                conn.execute(
                    """
                    INSERT INTO jobs (
                        id, account_id, key_id, mode, status, prompt,
                        duration_sec, license, instrumental,
                        credits_charged, charged_period_start
                    )
                    VALUES (
                        %s, %s, %s, 'test', 'queued', %s,
                        30, 'royalty_free', false, 0, %s
                    )
                    """,
                    (
                        job_id,
                        account_id,
                        key_id,
                        "[mock:fail]",
                        account["period_start"]
                    )
                )

                conn.execute(
                    """
                    INSERT INTO ledger (
                        account_id, key_id, job_id, mode, kind,
                        credits, credits_if_live, period_start, note
                    )
                    VALUES (%s, %s, %s, 'test', 'charge', 0, 1, %s, %s)
                    """,
                    (
                        account_id,
                        key_id,
                        job_id,
                        account["period_start"],
                        "Worker failure test"
                    )
                )

        claimed_job = claim_job(worker_id, job_id)

        if not claimed_job:
            raise AssertionError("Test job could not be claimed")

        process_job(claimed_job)

        with pool().connection() as conn:
            result = conn.execute(
                """
                SELECT status, error_code
                FROM jobs
                WHERE id = %s
                """,
                (job_id,)
            ).fetchone()

            refund_count = conn.execute(
                """
                SELECT COUNT(*) AS count
                FROM ledger
                WHERE job_id = %s AND kind = 'refund'
                """,
                (job_id,)
            ).fetchone()["count"]

        if result["status"] != "failed":
            raise AssertionError(f"Expected failed, got {result['status']}")

        if refund_count != 1:
            raise AssertionError(f"Expected 1 refund, got {refund_count}")

        refund_generation(job_id, "duplicate_test", "Duplicate refund test")

        with pool().connection() as conn:
            final_count = conn.execute(
                """
                SELECT COUNT(*) AS count
                FROM ledger
                WHERE job_id = %s AND kind = 'refund'
                """,
                (job_id,)
            ).fetchone()["count"]

        if final_count != 1:
            raise AssertionError(f"Duplicate refund detected: {final_count}")

        print("All providers failure handling: PASSED")
        print("Job marked as failed: PASSED")
        print("Refund recorded exactly once: PASSED")
        print(f"Failure code: {result['error_code']}")

    finally:
        close_pool()


if __name__ == "__main__":
    main()
