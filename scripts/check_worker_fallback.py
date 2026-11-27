from app.db import pool, close_pool
from app.ids import new_id
from app.security import generate_api_key
from app.services.worker import claim_job, process_job


def main():
    account_id = None
    key_id = new_id("key")
    job_id = new_id("job")

    try:
        with pool().connection() as conn:
            account = conn.execute(
                """
                INSERT INTO accounts (name, plan_id, period_start)
                VALUES ('Worker Fallback Test', 'starter', date_trunc('month', now()))
                RETURNING id
                """
            ).fetchone()
            account_id = account["id"]

            secret, prefix, key_hash = generate_api_key("test")

            conn.execute(
                """
                INSERT INTO api_keys (
                    id, account_id, name, mode, scopes, prefix, key_hash
                )
                VALUES (%s, %s, 'Fallback test', 'test', %s, %s, %s)
                """,
                (key_id, account_id, ["generations:write"], prefix, key_hash)
            )

            conn.execute(
                """
                INSERT INTO jobs (
                    id, account_id, key_id, mode, status,
                    prompt, duration_sec, license, instrumental
                )
                VALUES (
                    %s, %s, %s, 'test', 'queued',
                    '[mock:fail_primary] Generate instrumental music',
                    3, 'royalty_free', TRUE
                )
                """,
                (job_id, account_id, key_id)
            )

        job = claim_job("worker-fallback-test", job_id)
        assert job is not None

        process_job(job)

        with pool().connection() as conn:
            result = conn.execute(
                """
                SELECT status, model, output_key
                FROM jobs
                WHERE id = %s
                """,
                (job_id,)
            ).fetchone()

        assert result["status"] == "succeeded", result
        assert result["model"] == "mock-backup-sine-v1", result
        assert result["output_key"]

        print("Primary provider failure simulation: PASSED")
        print("Backup provider fallback: PASSED")
        print("Job completed successfully: PASSED")

    finally:
        with pool().connection() as conn:
            conn.execute("DELETE FROM jobs WHERE id = %s", (job_id,))
            conn.execute("DELETE FROM api_keys WHERE id = %s", (key_id,))
            if account_id:
                conn.execute(
                    "DELETE FROM accounts WHERE id = %s",
                    (account_id,)
                )
        close_pool()


if __name__ == "__main__":
    main()