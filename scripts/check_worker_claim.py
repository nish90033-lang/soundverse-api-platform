import threading
from concurrent.futures import ThreadPoolExecutor

from app.db import pool, close_pool
from app.services.worker import claim_job
from app.ids import new_id
from app.security import generate_api_key


def main():
    account_id = None
    key_id = new_id("key")
    job_id = new_id("job")

    try:
        with pool().connection() as conn:
            account = conn.execute(
                """
                INSERT INTO accounts (name, plan_id, period_start)
                VALUES ('Worker Claim Test', 'starter', date_trunc('month', now()))
                RETURNING id
                """
            ).fetchone()
            account_id = account["id"]

            secret, prefix, key_hash = generate_api_key("test")

            conn.execute(
                """
                INSERT INTO api_keys (id, account_id, name, mode, scopes, prefix, key_hash)
                VALUES (%s, %s, 'Worker test', 'test', %s, %s, %s)
                """,
                (key_id, account_id, ["generations:write"], prefix, key_hash)
            )

            conn.execute(
                """
                INSERT INTO jobs (
                    id, account_id, key_id, mode, status,
                    prompt, duration_sec, license
                )
                VALUES (%s, %s, %s, 'test', 'queued',
                        'Worker claim test', 3, 'royalty_free')
                """,
                (job_id, account_id, key_id)
            )

        barrier = threading.Barrier(10)

        def claim(index):
            barrier.wait()
            return claim_job(f"worker-{index}", job_id)

        with ThreadPoolExecutor(max_workers=10) as executor:
            results = list(executor.map(claim, range(10)))

        claimed = [job for job in results if job is not None]

        assert len(claimed) == 1, f"Expected 1 claim, got {len(claimed)}"
        assert claimed[0]["id"] == job_id

        print("Concurrent worker claim protection: PASSED")
        print("Workers competing: 10")
        print("Unique job claims: 1")

    finally:
        with pool().connection() as conn:
            conn.execute("DELETE FROM jobs WHERE id = %s", (job_id,))
            conn.execute("DELETE FROM api_keys WHERE id = %s", (key_id,))
            if account_id:
                conn.execute("DELETE FROM accounts WHERE id = %s", (account_id,))
        close_pool()


if __name__ == "__main__":
    main()