from pathlib import Path

from app.config import settings
from app.db import pool, close_pool
from app.ids import new_id
from app.security import generate_api_key
from app.services.worker import claim_job, process_job


def main():
    account_id = None
    key_id = new_id("key")
    job_id = new_id("job")
    output_key = None

    try:
        with pool().connection() as conn:
            account = conn.execute(
                """
                INSERT INTO accounts (name, plan_id, period_start)
                VALUES ('Worker Process Test', 'starter', date_trunc('month', now()))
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
                VALUES (%s, %s, 'Worker process test', 'test', %s, %s, %s)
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
                    'A relaxing instrumental track', 3, 'royalty_free', TRUE
                )
                """,
                (job_id, account_id, key_id)
            )

        job = claim_job("worker-process-test", job_id)
        assert job is not None
        assert job["status"] == "running"

        process_job(job)

        with pool().connection() as conn:
            result = conn.execute(
                """
                SELECT status, model, output_key, output_format,
                       output_duration_sec, error_code
                FROM jobs
                WHERE id = %s
                """,
                (job_id,)
            ).fetchone()

        assert result["status"] == "succeeded", result
        assert result["output_key"]
        assert result["output_format"] == "wav"
        assert result["output_duration_sec"] > 0

        output_key = result["output_key"]
        output_path = Path(settings.storage_dir).resolve() / output_key
        assert output_path.is_file()
        assert output_path.stat().st_size > 0

        print("Worker job processing: PASSED")
        print("Mock audio generation: PASSED")
        print("Audio file storage: PASSED")
        print("Job status transition: PASSED")
        print(f"Generated model: {result['model']}")

    finally:
        with pool().connection() as conn:
            conn.execute("DELETE FROM jobs WHERE id = %s", (job_id,))
            conn.execute("DELETE FROM api_keys WHERE id = %s", (key_id,))
            if account_id:
                conn.execute(
                    "DELETE FROM accounts WHERE id = %s",
                    (account_id,)
                )

        if output_key:
            output_path = Path(settings.storage_dir).resolve() / output_key
            output_path.unlink(missing_ok=True)

        close_pool()


if __name__ == "__main__":
    main()